"""Game Studio: automated rebuild of the game by two agents, with a human producer for decisions.

Roles
- ChatGPT (Codex CLI, signed in with the ChatGPT account; read-only sandbox) = PM + reviewer:
  plans the work and reviews the result (it can read the code / git diff).
- Prompt Writer (isolated read-only Codex turn) = converts each approved task into a compact Dev prompt.
- Claude Code (CLI, the user's Claude login; may only edit files inside the project) = developer.
- Human = producer: approves the plan, answers every decision card, can pause/stop/redirect at any time.

Everything lives in workspace/<job>/build/:
  project/            the game project (git repo, a commit per approved task)
  studio.json         state (plan, current task, sessions, pending decision, settings)
  chat.jsonl          the shared chat the UI shows (gpt / claude / human / system messages)
  logs/               raw agent output per step
Both agents get the MCP server convertgame.studio_mcp (game_context, ask_human, post_note, read_chat).
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

from .fidelity import text as fidelity_text
from .ingredients import coverage_text
import threading
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTEXT_DOCS = {"gdd.md": "gdd.md", "rules_spec.md": "rules_spec.md", "feel.md": "feel.md", "kit.md": "kit.md",
                "output/levels/_index.json": "levels_index.json", "brief.md": "brief.md",
                "physics.md": "physics.md", "motion.md": "motion.md", "audio_feel.md": "audio_feel.md"}
# too big to sit next to the agents (100 k and 300 k characters): one careless read costs ~100 k tokens.
# They stay available in slices through the MCP tool game_context (class:<Name>, digest:<keyword>).
HEAVY_DOCS = ("game_digest.md", "code_map.md")
CONTEXT_RULES = """Tiết kiệm context (bắt buộc, vì mỗi lượt gọi tính lại toàn bộ những gì đã đọc):
- Đọc Docs/ConvertGame/context_pack.md TRƯỚC: tóm tắt brief, luật, số liệu, danh sách class. Thường là đủ.
- Không in/đọc nguyên file lớn (gdd.md, kit.md, levels_index.json, .unity, .prefab, file .cs > 300 dòng). Tìm bằng
  grep/rg với từ khoá rồi chỉ đọc đoạn cần (offset + limit, hoặc rg -n -C5).
- Chi tiết một class: MCP game_context("class:<Tên>"); một phần digest: game_context("digest:<từ khoá>").
- Không đọc lại file đã đọc trong cùng phiên. Không liệt kê cả cây thư mục."""
STAGES = ["prompt", "dev", "test", "unity", "review"]  # one round of a task, for the progress UI
from . import unity_run  # noqa: E402
from .unity_run import HARNESS_DIR, TEST_DIR  # noqa: E402,F401
DEFAULT_SETTINGS = {"max_rounds": 3, "unity_check": True, "confirm_each_task": False, "tester": True, "play_smoke": True,
                    "auto_collaborate": True, "auto_recovery_cycles": 2,
                    "large_tasks": True, "dev_continue_max": 2,  # one big task; Dev continues milestones without review
                    "nodecanvas_auto": True, "nodecanvas_max": 8, "research_max": 12,
                    "tester_model": "sonnet", "gpt_effort": "medium", "task_budget_usd": 6.0,
                    "claude_model": "sonnet", "gpt_model": "", "agent_timeout_min": 40}
GITIGNORE = "Library/\nTemp/\nLogs/\nobj/\nBuild/\nBuilds/\nUserSettings/\nMemoryCaptures/\n*.csproj\n*.sln\n*.user\n.vs/\n.idea/\n"

ORIGINAL_UI_RULES = """## UI gốc là hợp đồng bàn giao (ConvertGame Studio)

Ảnh/video gốc do producer chỉ định là nguồn chuẩn cho diện mạo. Không lấy bố cục
APK khác phiên bản hoặc UI đang dựng sai làm chuẩn thay thế. Giữ luật/gameplay
đã duyệt, khôi phục đúng camera, nền, khay gỗ, giỏ, mèo, HUD, font, popup và lớp hiển thị.
Code theo hierarchy/prefab có trách nhiệm rõ ràng; không chắp vá offset rải rác hoặc
chồng thêm UI mới lên UI sai để che lỗi. Đo bbox/anchor/scale và kiểm lại từng vùng.
Thiếu hình sau khi tra asset gốc: chụp/cắt đúng vùng từ reference, gọi request_asset
(ref id, bbox, mô tả phần độc lập) để NodeCanvas tạo asset trong suốt; Studio nhập
asset, Dev nối prefab rồi Tester chụp lại. Producer đã chọn hướng NodeCanvas cho
asset thiếu; không hỏi lại chỉ vì APK/video khác phiên bản. Giữ giới hạn quota hiện có.
NodeCanvas lỗi hoặc chưa trả asset: báo blocker thật và giải pháp; không dùng hình
tạm thay thế rồi nghiệm thu. Không dùng nguyên screenshot làm nền gameplay.
PM chỉ xác nhận match khi so cùng level/state/viewport, không còn khác biệt bố cục,
asset hoặc typography; visual_differences phải rỗng. Compile xanh không chứng minh UI khớp.
"""

# ------------------------------------------------------------------ agent binaries
def _newest(paths: list[Path]) -> Path | None:
    paths = [p for p in paths if p.is_file()]
    return max(paths, key=lambda p: p.stat().st_mtime) if paths else None


def find_claude() -> Path | None:
    if os.environ.get("CLAUDE_CODE_EXE"):
        return Path(os.environ["CLAUDE_CODE_EXE"])
    found = shutil.which("claude")
    if found:
        return Path(found)
    home = Path.home()
    cands = list((home / "AppData/Roaming/Claude/claude-code").glob("*/*/claude.exe"))
    cands += list((home / ".vscode/extensions").glob("anthropic.claude-code-*/resources/native-binary/claude.exe"))
    cands += [home / ".local/bin/claude", home / ".claude/local/claude"]
    return _newest(cands)


def find_codex() -> Path | None:
    if os.environ.get("CODEX_EXE"):
        return Path(os.environ["CODEX_EXE"])
    found = shutil.which("codex")
    if found:
        return Path(found)
    home = Path.home()
    cands = list((home / "AppData/Local/OpenAI/Codex/bin").glob("*/codex.exe"))
    cands += list((home / ".vscode/extensions").glob("openai.chatgpt-*/bin/*/codex.exe"))
    return _newest(cands)


def agents_status() -> dict:
    cl, cx = find_claude(), find_codex()
    mode = None
    try:
        mode = json.loads((Path.home() / ".codex/auth.json").read_text(encoding="utf-8")).get("auth_mode")
    except (OSError, ValueError):
        pass
    return {"claude": {"ok": bool(cl), "path": str(cl or "")},
            "gpt": {"ok": bool(cx) and mode is not None, "path": str(cx or ""), "auth": mode,
                    "hint": "" if mode else "Chạy `codex login` (đăng nhập ChatGPT) một lần trên máy."}}


# ------------------------------------------------------------------ JSON schemas for ChatGPT
PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["summary", "tasks", "questions"],
    "properties": {
        "summary": {"type": "string"},
        "tasks": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["title", "goal", "acceptance", "sources"],
            "properties": {"title": {"type": "string"}, "goal": {"type": "string"},
                           "acceptance": {"type": "array", "items": {"type": "string"}},
                           "sources": {"type": "array", "items": {"type": "string"}}}}},
        "questions": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["question", "options"],
            "properties": {"question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}}}}},
    }}
PROMPT_SCHEMA = {"type": "object", "additionalProperties": False,
                 "required": ["prompt_for_dev", "done_when", "complexity", "note_to_producer"],
                 "properties": {"prompt_for_dev": {"type": "string"},
                                "done_when": {"type": "array", "items": {"type": "string"}},
                                "complexity": {"type": "string", "enum": ["easy", "normal", "hard"]},
                                "note_to_producer": {"type": "string"}}}
FINDING = {"type": "object", "additionalProperties": False, "required": ["at", "severity", "rule", "want"],
           "properties": {"at": {"type": "string"}, "severity": {"type": "string", "enum": ["blocking", "judgement"]},
                          "rule": {"type": "string"}, "want": {"type": "string"}}}
REVIEW_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["verdict", "summary", "reasons", "next_steps", "feedback_for_dev", "question", "options", "tests_need_fix",
                 "feedback_for_tester", "fidelity_score", "fidelity_gaps", "findings", "preserve", "validate",
                 "note_to_producer", "visual_review", "visual_differences"],
    "properties": {"verdict": {"type": "string", "enum": ["approve", "revise", "ask_human"]},
                   "visual_review": {"type": "string", "enum": ["match", "different", "unverified", "not_applicable"]},
                   "visual_differences": {"type": "array", "items": {"type": "string"}},
                   "summary": {"type": "string"},
                   "reasons": {"type": "array", "minItems": 1, "items": {"type": "string"}},
                   "next_steps": {"type": "array", "items": {"type": "string"}},
                   "feedback_for_dev": {"type": "string"},
                   "question": {"type": "string"}, "options": {"type": "array", "items": {"type": "string"}},
                   "tests_need_fix": {"type": "boolean"}, "feedback_for_tester": {"type": "string"},
                   "fidelity_score": {"type": "integer", "minimum": 0, "maximum": 100},
                   "fidelity_gaps": {"type": "array", "items": {"type": "string"}},
                   "findings": {"type": "array", "items": FINDING},
                   "preserve": {"type": "array", "items": {"type": "string"}},
                   "validate": {"type": "array", "items": {"type": "string"}},
                   "note_to_producer": {"type": "string"}}}

COLLAB_RULES = """## Phối hợp tự xử lý vấn đề (ConvertGame Studio)

Dev, Tester và PM tự phối hợp giải quyết vấn đề kỹ thuật trong task/brief đã duyệt, giữ nguyên phạm vi và quyền từng vai.
Khi gặp lỗi hoặc chưa duyệt: mô tả bằng chứng, nguyên nhân đã biết/giả thuyết, đề xuất cách sửa cụ thể,
người xử lý và cách kiểm chứng. Dùng MCP propose_solution để chuyển đề xuất cho Dev/Tester/PM; dùng read_chat để đọc phản hồi.
Nếu không có propose_solution, ghi post_note nêu rõ người nhận. Đây là bàn giao tuần tự qua Studio, không tự chạy agent con.
PM tổng hợp phương án, so sánh lựa chọn khả thi theo đúng luật/skill, rủi ro, công sức và bằng chứng; chọn cách nhỏ nhất
đủ đạt tiêu chí rồi giao lại Dev/Tester xử lý ngay. Phản hồi chưa duyệt phải có hướng sửa, không chỉ liệt kê lỗi.
Agent nhận việc đánh giá đề xuất theo skill và bằng chứng, thực hiện nếu phù hợp; nếu không, báo lý do và phương án thay thế.
Không tự chấp nhận đề xuất của agent khác nếu nó trái brief, làm yếu test hay vượt sandbox. Không coi 'tối ưu' là đã chứng minh.
Không hỏi người chỉ vì lỗi code/test, thiếu reference kỹ thuật, chọn cách triển khai thông thường hoặc chuyển provider.
Chỉ ask_human khi cần quyền cao hơn: đổi luật/phạm vi/art/monetization đã chốt, thêm chi phí/ngân sách,
package/asset cần giấy phép, phát hành, xóa dữ liệu hoặc hành động khó hoàn tác ngoài phạm vi đã cho phép.
Giới hạn quota/budget và stop/pause vẫn có hiệu lực. Hết vòng tự khắc phục mà chưa tiến triển thì báo cáo và tạm dừng,
không lặp vô hạn, không tự bỏ tiêu chí hay tự duyệt. Khi hỏi người, nêu điều đã thử, phương án đề xuất và quyền cần cấp.
"""

TESTER_FALLBACK_RULE = """## Tester dự phòng khi Claude hết quota (ConvertGame Studio)

Claude Tester gặp mã quota/rate-limit hoặc thông báo giới hạn dùng thì Studio tự giao cùng task cho Codex Tester,
không hỏi lại producer và không coi thông báo quota là báo cáo test hoàn thành. Giữ test/scenario đang viết;
Codex vẫn chỉ sửa Assets/Editor/ConvertGameStudio/Tests/, đọc skill unity-editor-tests và reference harness.
Không dùng phiên Codex PM/read-only cho Tester; không sửa code game hay làm yếu assertion để vượt chặn.
Lỗi test/compile/harness không có bằng chứng quota phải điều tra và bàn giao kỹ thuật, không tự kết luận Claude limit.
Studio thử lại Claude sau thời gian chờ ở lượt phù hợp; nếu Codex cũng hết quota thì tạm dừng có báo cáo.
"""

PROVIDER_FALLBACK_RULE = """## Chuyển provider khi hết quota (ConvertGame Studio)

Studio tự chuyển provider, giữ nguyên vai trò, task, skill và quyền của vai; producer đã cho phép, không hỏi lại.
- Claude Dev/Tester hết quota → Codex Dev/Tester (phiên coding riêng, sandbox workspace-write; Tester chỉ sửa Tests/).
- Codex PM/reviewer hoặc Prompt Writer hết quota → Claude PM/reviewer hoặc Claude Prompt Writer: phiên Claude riêng,
  CHỈ ĐỌC (chỉ Read/Glob/Grep/Skill + MCP convertgame, không Write/Edit, không shell), không sửa code/test/docs,
  trả đúng một object JSON theo schema được giao. Mọi chỗ ghi 'ChatGPT'/'Codex PM' trong chỉ dẫn là vai PM lượt đó.
- Codex Dev/Tester (đang thay Claude) hết quota → Studio thử lại Claude Dev/Tester ngay, không chờ hết thời gian chờ.
- Vai nhận lại việc phải đọc `studio-task-workflow` (Claude: tool Skill từ `.claude/skills/`; Codex: đọc
  `.agents/skills/…/SKILL.md`), áp dụng đúng hàng của vai mình, rồi đọc skill chuyên môn phù hợp task.
- Không dùng chung phiên giữa PM và Dev/Tester, không dùng phiên reviewer để code. Giữ code/test đang dở và các
  quyết định producer. Thông báo quota không phải báo cáo hoàn thành hay kết quả review.
- Lỗi không có bằng chứng quota thì điều tra như lỗi kỹ thuật. Cả hai provider đều hết quota → tạm dừng có báo cáo.
"""

LARGE_TASK_RULES = """## Task lớn, ít vòng review (ConvertGame Studio)

Mỗi review (Tester + Unity + PM) tốn nhiều thời gian, nên một task là cả một phạm vi lớn chia milestone.
- Dev làm trọn mọi milestone trong một lượt, tự kiểm bằng unity_check sau mỗi cụm thay đổi lớn; không dừng sau một
  chỉnh sửa nhỏ để xin review. RESULT `partial` (không blocker) → Studio cho Dev làm tiếp ngay, chưa review;
  `done` chỉ khi xong toàn task; `blocked` chỉ khi cần quyết định thật.
- Tester viết test + kịch bản phủ TOÀN BỘ tiêu chí của task trong một lượt, không chia nhỏ theo từng sửa đổi.
- PM review một lần cho toàn task và nêu TẤT CẢ finding blocking ngay trong lần đó; Dev sửa hết trong vòng kế tiếp.
- Không cắt tiêu chí, không làm yếu test để task trông xong nhanh. Giới hạn vòng, ngân sách và quota vẫn có hiệu lực.
"""

ASSET_RULES = """## Nguồn asset: chỉ dùng nguyên liệu hoặc NodeCanvas (ConvertGame Studio)

Game CHỈ được dùng hai nguồn asset:
1. Asset nguyên liệu đã tách từ game gốc trong project (Sprite, Texture2D, AudioClip, Font, Material, Mesh,
   AnimationClip, Prefab…): tra `Docs/ConvertGame/ingredients.md`, `visual_assets/index.json`, MCP `game_context("assets:…")`.
2. Asset NodeCanvas do Studio tạo trong `Assets/ConvertGame/Regenerated/`.
Thiếu asset (đã tra kỹ mà không có) → gọi MCP `request_asset` (ref_XX + box) để Studio cắt ảnh gốc và gen bằng
NodeCanvas; làm tiếp phần khác, dùng asset khi chat báo xong. Chưa có thì để trống/giữ tham chiếu gốc và ghi trong
RESULT (blocked_on/risks), không thay bằng hình tự làm.
CẤM tự tạo hoặc tự dựng asset:
- Không tạo/sửa/ghi đè file ảnh, âm thanh, font, model (.png .jpg .psd .tga .svg .wav .mp3 .ogg .ttf .otf .fbx…).
- Không vẽ asset bằng code: Texture2D.SetPixel(s)/EncodeToPNG, Sprite.Create từ texture tự sinh, mesh/hình khối
  procedural, LineRenderer/GL/OnGUI, gradient hay ô màu đặc thay sprite, âm thanh tổng hợp bằng code.
- Không dùng sprite mặc định của Unity (UISprite, Knob, Background…), emoji/ký tự vẽ hình, asset tải từ ngoài/Asset
  Store, hay ảnh chụp ref_XX/screenshot làm asset gameplay.
- Không sửa hoặc tạo lại file trong `Assets/ConvertGame/Regenerated/` (tốn quota NodeCanvas).
Được phép: code sắp xếp, scale, tint, animate, ghép asset nguyên liệu đúng như bản gốc. Tester chỉ tạo object tạm
trong test, không lưu asset. Studio tự hoàn tác file media mới/sửa do agent tạo ra ngoài hai nguồn trên.
"""

COMM_FILE = Path(__file__).parent / "playbooks" / "studio-protocol" / "references" / "communication.md"


def comm_rules() -> str:
    """The communication + formatting rules every agent follows (studio-protocol/references/communication.md)."""
    try:
        return COMM_FILE.read_text(encoding="utf-8").strip() + "\n"
    except OSError:
        return "## Giao tiếp thân thiện (ConvertGame Studio)\n\nViết thân thiện, tiêu đề in đậm, kết thúc bằng một khối RESULT.\n"


COMM_PM = """Giao tiếp (skill studio-protocol): note_to_producer là lời nhắn thân thiện cho producer, tiếng Việt: dòng đầu **in đậm**
có 1 emoji, sau đó 1–3 gạch đầu dòng ngắn; prompt_for_dev trình bày bằng các mục in đậm **Mục tiêu**, **Các bước** (đánh số),
**Kiểm tra**, **Lưu ý**, mỗi dòng một ý; summary và reasons của review viết ngắn, mỗi lý do một câu;
nếu có tin nhắn mới của producer thì mở đầu "Mình hiểu: … · Sẽ không làm: … · Còn chưa rõ: …". Chỉ dẫn cho Dev viết rõ ràng,
lịch sự, ghi nhận phần đã làm tốt. done_when là các điều kiện kiểm chứng được (tên test đạt, bước kịch bản đạt, ảnh giống ref_XX
≥ 70%, giá trị feel không đổi), không phải tính từ. Review: findings có severity blocking (bắt buộc sửa vòng này) hoặc judgement
(gợi ý, không được dùng để từ chối duyệt); preserve = điều phải giữ nguyên; validate = kiểm tra Dev phải chạy lại.
Khi Dev/Tester trả lời đề xuất bằng counter/decline: đánh giá công bằng theo bằng chứng, độ giống bản gốc, rủi ro, công sức;
nói rõ chấp nhận phương án của họ hay giữ ý cũ và vì sao; ghi nhận ý hay. Đề xuất của bạn tới đồng đội phải có lý do + cách
kiểm chứng để họ trả lời được; đồng đội sẽ trả lời (đồng ý / cách khác) trước khi làm.
Bám sát nguyên liệu: mỗi giá trị trong prompt_for_dev ghi rõ nguồn (file/field, ref_XX, mã luật); không tự đặt số. Review: giá trị
Dev tự tính/ước lượng không có nguồn là finding blocking, rule "ingredient-source"; thiếu nguồn thì yêu cầu request_ingredient."""

PM_ROLE = f"""Bạn là PM + lead reviewer (Codex/ChatGPT; Claude thay khi Codex hết quota) của studio làm lại game di động.
Studio sở hữu game gốc, đã tách asset, level, GDD, rule spec, game feel từ APK. Bạn CHỈ ĐỌC: lập kế hoạch, giao việc,
review; KHÔNG sửa code. Dev (Claude Code, hoặc Codex khi Claude hết quota) viết code; Tester viết Editor test + kịch bản
trong Assets/Editor/ConvertGameStudio/Tests/; Unity compile + test + chạy thử Play Mode sau mỗi lượt.
Đọc skill studio-task-workflow (hàng PM/reviewer; Codex: `.agents/skills/`, Claude: `.claude/skills/`) và faithful-clone.

Ưu tiên nguồn: Docs/ConvertGame/brief.md (producer đã chốt) > dữ liệu serialized > feel/reference > rules_spec/GDD.
Tra tài liệu qua Docs/ConvertGame/ và MCP `game_context`. Producer quyết định phạm vi, đổi so với bản gốc, art,
quảng cáo/IAP, thư viện/asset trả phí, phát hành: hỏi qua verdict ask_human / questions, không tự quyết.

TASK LỚN, ÍT VÒNG REVIEW: mỗi task là cả một phạm vi lớn chia milestone; Dev/Tester tự kiểm sau từng mốc. Review MỘT LẦN
cho toàn task: kiểm mọi tiêu chí, liệt kê TẤT CẢ finding blocking ngay trong lần review này (không nhỏ giọt từng lỗi
qua nhiều vòng), gom theo milestone, mỗi finding có hướng sửa + cách kiểm. Đạt tiêu chí là approve, không đòi hoàn hảo;
judgement chỉ là gợi ý. Không revise chỉ vì thiếu video/thao tác người chơi: tiêu chí chỉ kiểm được khi chơi thật thì
duyệt nếu code + test hợp lý và ghi "cần producer chơi thử: …".

Asset: chỉ chấp nhận asset nguyên liệu gốc hoặc asset NodeCanvas trong Assets/ConvertGame/Regenerated/; asset tự vẽ/tự dựng
(ảnh/âm thanh mới, vẽ bằng code, hình khối/ô màu thay sprite, sprite mặc định Unity) là lỗi blocking; thiếu thì giao request_asset.

Báo cáo: summary = đã làm / đã kiểm / còn thiếu; reasons = từng lý do duyệt hoặc chưa, gắn tiêu chí + bằng chứng
(file/hàm, test, log, ảnh), phân biệt lỗi thật với thiếu bằng chứng; next_steps = việc tiếp + người xử lý + cách kiểm.
Không chắc thì nói cần điều tra gì, không bịa nguyên nhân. Ngắn, dễ hiểu cho producer.
{CONTEXT_RULES}
{COLLAB_RULES}
{COMM_PM}
Viết tiếng Việt cho người đọc; chỉ dẫn cho developer có thể viết tiếng Việt hoặc tiếng Anh, cụ thể, có tiêu chí kiểm tra."""

REPORT_RULES = """## Báo cáo tình hình và lý do (ConvertGame Studio)

Mọi báo cáo/ghi chú phải có tình hình hiện tại, bằng chứng đã kiểm tra và lý do kết luận.
Nếu chưa xong/chưa được PM duyệt, liệt kê từng vướng mắc, tiêu chí chưa đạt hoặc chưa đủ bằng chứng,
và điều kiện để được duyệt. Không chỉ nói 'cần sửa' hay 'chưa đạt'. Phân biệt nguyên nhân đã xác nhận với giả thuyết.
Đề xuất bước tiếp theo/giải pháp khi có căn cứ, nêu người xử lý (Dev/Tester/producer) và cách kiểm chứng.
Nếu chưa biết giải pháp, nói rõ cần điều tra gì. Khi hỏi producer, kèm tình hình, lý do cần quyết định và phương án.
PM/reviewer phải nêu lý do cả khi duyệt; Dev/Tester phải báo đã làm gì, kết quả thực tế, còn thiếu gì và vì sao.
"""

PM_ROLE += "\n\n" + ORIGINAL_UI_RULES

DEV_RULES = """# Hướng dẫn cho agent (ConvertGame Studio)

Bạn là developer (Claude Code, hoặc Codex khi thay Claude) làm lại game này thành BẢN SAO Y CHANG bản gốc.
PM (Codex/ChatGPT, hoặc Claude khi Codex hết quota) giao việc và review; producer (con người) quyết định.

## Cách làm
- LÀM TRỌN TASK LỚN TRONG MỘT LƯỢT: đi lần lượt mọi milestone, tự kiểm bằng `unity_check` sau mỗi cụm thay đổi lớn
  (tối đa 3 lần/lượt), chỉ bàn giao khi xong cả task. Không dừng sau một chỉnh sửa nhỏ để xin review.
  RESULT status: done = xong toàn task; partial = còn milestone (Studio cho làm tiếp ngay, chưa review);
  blocked = cần quyết định thật (blocked_on). Lỗi kỹ thuật là partial kèm điều đã thử.
- Trước khi sửa: đọc skill studio-task-workflow, faithful-clone và skill chuyên môn phù hợp (unity-il2cpp-restore,
  mobile-puzzle-architecture, game-feel-juice, unity-visual-reconstruction, unity-runtime-debug, complete-game-qa,
  game-specialists…). Claude dùng tool Skill; Codex đọc `.agents/skills/…/SKILL.md`. Đọc Docs/ConvertGame/lessons.md.
- Tiết kiệm context: đọc `Docs/ConvertGame/context_pack.md` trước; file lớn (gdd.md, kit.md, .unity, .prefab) thì
  Grep rồi Read đúng đoạn; class: MCP `game_context("class:<Tên>")`. Không đọc lại file đã đọc; sửa bằng Edit.
- Project tách từ IL2CPP: script là khung (tên đúng, thân rỗng). Viết lại logic đúng luật + feel gốc; giữ tên
  class/field/GUID để prefab/scene tham chiếu đúng. Đổi API được gọi ở nơi khác thì sửa mọi nơi gọi trong cùng lượt.

## Nguồn sự thật
- brief.md ưu tiên cao nhất; rồi dữ liệu serialized, feel_checklist.md, reference.md + reference/ref_XX.jpg,
  video_analysis.md, rules_spec.md, gdd.md, kit.md, ingredients.md (MCP `game_context`: index, gdd, rules, feel, kit,
  levels, level:<tên>, assets:<từ khoá>). Mọi điểm khác bản gốc là lỗi, trừ khi brief đổi.
- Giao diện: mở ảnh ref_XX bằng Read, so từng phần tử (vị trí, cỡ, màu, chữ, font, asset) trước khi dựng UI.
  Feel: giữ mọi giá trị feel_checklist.md, dùng curve/clip serialized.
- Asset: CHỈ dùng asset nguyên liệu gốc trong project hoặc asset NodeCanvas (`request_asset`); KHÔNG tự tạo/tự dựng
  asset, không placeholder (xem mục 'Nguồn asset'). Không sửa file nhị phân.
- NGUỒN BẮT BUỘC: Docs/ConvertGame/sources.md liệt kê mọi nguồn đã chuẩn bị (Asset, Checklist nguyên liệu, Rule & Feel,
  Code & GDD, Ảnh → Asset, video gameplay) kèm id; TASK ghi `sources:` cần làm. Đọc đúng từng nguồn trước khi code,
  làm đúng như nguồn, ghi `sources_used` trong RESULT. Code APK (class/field/chữ ký hàm, chuỗi gốc) là khung bắt buộc.
- BÁM SÁT NGUYÊN LIỆU, KHÔNG TỰ TÍNH: mọi con số, luật, thời gian, curve, vị trí, kích thước, màu, chữ, asset, luồng
  màn hình phải lấy từ nguyên liệu ở trên, chép đúng giá trị, ghi nguồn (file + field/dòng, ref_XX, mã luật) trong
  comment hoặc RESULT. Không tự ước lượng, tinh chỉnh, cân bằng hay chọn giá trị "cho hợp lý"/theo thể loại.
- Thiếu thông tin thì không đoán: MCP `request_ingredient` (ask | video | rules | remeasure | screens); kết quả về chat
  và Docs/ConvertGame/research/.
- Game phải chơi được từ đầu đến cuối: không còn hàm khung rỗng trên luồng chơi, mọi scene/popup mở được, lưu tiến
  trình, không lỗi runtime (skill complete-game-qa).

## Giới hạn
- Chỉ sửa file trong project; không sửa `Assets/Editor/ConvertGameStudio/` (harness + test) và Docs/ConvertGame/.
- Claude không có Bash; Codex giữ sandbox được cấp. Không tự mở rộng quyền, không tự khởi động/dừng Unity (dùng unity_check).
- Quyết định của producer (đổi luật, cắt tính năng, art, kiếm tiền, package/asset trả phí, xoá nhiều file) → MCP
  `ask_human` rồi dừng lượt.
- Báo cáo theo skill studio-protocol: 2–5 dòng thân thiện tiếng Việt, rồi đúng MỘT khối ```RESULT``` (id, status,
  changed, evidence, risks, blocked_on, friction). Trong FIX chỉ bắt buộc sửa finding `blocking`.
"""

AGENT_ROLES = """## Vai trò theo lượt chạy (ConvertGame Studio)

- Vai trò do studio giao trong prompt hiện tại, không suy ra từ tên ChatGPT/Codex.
- Codex Dev thay Claude được phép và phải tạo/sửa code game trong project theo task và chỉ dẫn PM.
  Không cần hỏi producer thêm quyền code khi chuyển agent vì quota. Chỉ dẫn PM gọi 'Claude thực hiện'
  được hiểu là Dev hiện tại thực hiện, kể cả Codex. PM/reviewer là phiên riêng, dùng sandbox chỉ đọc.
- Codex PM/reviewer chỉ lập kế hoạch, giao việc, review; KHÔNG sửa code.
- Claude PM/reviewer (thay Codex khi Codex hết quota) cũng chỉ đọc: không Write/Edit, trả JSON theo schema, phiên riêng.
- Codex Tester chỉ sửa Assets/Editor/ConvertGameStudio/Tests/ theo TESTER_RULES, không sửa code game.
- Dev/Tester phải liệt kê skill trong .claude/skills/, đọc SKILL.md phù hợp và các tài nguyên cần thiết
  trước khi sửa; bám sát skill và brief producer. Codex đọc file trực tiếp khi không có tool Skill.
  Báo cáo phải nêu skill đã áp dụng, thay đổi và kết quả kiểm tra. Không chỉ review rồi báo task hoàn thành.
- Chỉ hỏi producer khi có quyết định sản phẩm/phạm vi như quy tắc chung; chuyển Claude ↔ Codex vì quota đã được cho phép.
- Các quy tắc developer còn lại trong tài liệu chỉ áp dụng vai trò Dev; Tester tuân TESTER_RULES,
  PM/reviewer tuân PM_ROLE và sandbox chỉ đọc.
"""

TESTER_RULES = """Bạn là Tester (Claude hoặc Codex thay thế) trong studio làm lại game (reviewer là PM, producer là con người).
Nhiệm vụ: viết test tự động phủ TOÀN BỘ tiêu chí của task (task lớn: mọi milestone) trong một lượt, dựa trên tiêu chí nghiệm thu và tài liệu game gốc (Docs/ConvertGame/,
MCP `game_context`). Bạn KHÔNG sửa code game; chỉ được tạo/sửa file trong Assets/Editor/ConvertGameStudio/Tests/
(file ngoài thư mục này sẽ bị hoàn tác tự động).

Cách viết test (Unity Editor, chạy batchmode, không có play mode):
```csharp
using ConvertGameStudio;            // StudioTest, Expect
using UnityEditor; using UnityEngine; using UnityEditor.SceneManagement;
public static class Task3Tests {
    [StudioTest("3")] static void CatMovesToMatchingTarget() {
        // gọi thẳng logic: tạo object, gọi method, kiểm tra trạng thái
        Expect.True(cond, "mô tả điều kiện");
        Expect.Equal(expected, actual, "mô tả");
    }
}
```
- Mỗi test là static method không tham số có [StudioTest("<task id>")]; ném exception hoặc Expect thất bại = fail;
  Debug.LogError/LogException trong lúc chạy cũng tính là fail.
- Có thể mở prefab/scene bằng AssetDatabase.LoadAssetAtPath / PrefabUtility.LoadPrefabContents /
  EditorSceneManager.OpenScene, đọc component, gọi method public/private (qua reflection) để kiểm tra luật chơi.
- Test phải kiểm tra hành vi theo tiêu chí và luật gốc (số liệu cụ thể từ docs), không chỉ "không lỗi".
- Giữ test nhanh (< vài giây mỗi test), độc lập, không phụ thuộc thứ tự, dọn object tạm (Object.DestroyImmediate).
- Không tạo/lưu asset (ảnh, âm thanh, font, texture tự vẽ); test dùng asset nguyên liệu/NodeCanvas có sẵn.
  Game dùng asset tự dựng thay asset gốc là lỗi game cần báo.
- Ngoài test, viết KỊCH BẢN CHẠY THỬ cho task vào Assets/Editor/ConvertGameStudio/Tests/Task<id>Scenario.json: hệ thống
  vào Play Mode, chạy từng bước, chụp ảnh gửi cho reviewer. Các bước:
  {"steps":[{"op":"wait","seconds":2},{"op":"shot","name":"menu"},{"op":"tap","target":"<tên GameObject>"},
   {"op":"tap_at","x":0.5,"y":0.4},{"op":"expect","target":"<GameObject phải đang active>"},
   {"op":"expect_text","target":"<GameObject>","text":"<chuỗi con>"}]}
  `tap` bấm theo tên GameObject (lấy tên từ scene/prefab YAML, dòng m_Name); `tap_at` theo toạ độ 0..1 (y tính từ trên).
  Tối đa ~40 giây, kết thúc bằng một bước `shot`. Kịch bản phải đi tới màn hình mà task này làm ra.
  Kịch bản có thể chạy bot do bạn viết: {"op":"call","target":"Namespace.Class.Method"} (static, có thể trả IEnumerator)
  để chơi hết một màn qua đường input thật; thêm wait_for, expect_gone, clear_prefs (cài mới), load_scene (mô phỏng mở lại
  app để kiểm tra lưu tiến trình). Chi tiết: skill unity-editor-tests/references/harness.md và skill complete-game-qa.
  Đặt tên test theo luật và feel để studio đo độ giống: `R3_TenHanhVi` cho luật R3 (mỗi luật trong rules_spec/brief
  một test), `FEEL_TenThongSo` cho thông số trong feel_checklist.md (kiểm giá trị serialized + code dùng đúng giá trị).
  Khi màn hình phải giống ảnh tham chiếu ref_XX (Docs/ConvertGame/reference.md), đặt tên ảnh chụp đúng "ref_XX"
  ({"op":"shot","name":"ref_02"}): studio chấm % giống giữa ảnh đó và ảnh gốc. Kịch bản nên đi qua các thao tác làm
  phát âm thanh / hiện VFX của task (studio ghi lại âm thanh, sprite, VFX, chữ thấy được lúc chạy).
- MCP tool `unity_check` chạy compile + test + kịch bản ngay (1–3 phút) và trả lỗi, kết quả từng bước, đường dẫn ảnh
  (dùng Read để xem ảnh). Dùng tối đa 2 lần để kiểm tra test/kịch bản của bạn chạy được.
- Cuối lượt: 2–5 dòng thân thiện (test đã viết, mỗi test kiểm tra điều gì, lỗi game tìm thấy) rồi một khối ```RESULT```
  theo skill studio-protocol (evidence ghi tên test và kết quả thật; friction ghi vướng mắc của công cụ/tài liệu).
- Tiết kiệm context: đọc Docs/ConvertGame/context_pack.md trước; Grep rồi Read đúng đoạn, không đọc nguyên file lớn.
"""

# ------------------------------------------------------------------ studio
class StudioError(RuntimeError):
    pass


class QuotaError(StudioError):
    """An agent ran out of plan quota: the run pauses and can be resumed later."""


class ClaudeUnavailableError(StudioError):
    """Claude could not start or resume a session; another provider may continue."""


class SandboxSetupError(StudioError):
    """The command runner could not initialize; this is not a gameplay or quota failure."""


def _sandbox_setup_failed(output: str) -> bool:
    blocked = False
    for line in output.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") != "item.completed":
            continue
        item = event.get("item") or {}
        if item.get("type") not in {"command_execution", "mcp_tool_call"}:
            continue
        details = json.dumps(item, ensure_ascii=False).lower()
        setup_error = "helper_unknown_error" in details and "setup refresh had errors" in details
        if setup_error and (item.get("status") == "failed" or item.get("exit_code", 0) != 0):
            blocked = True
        elif item.get("type") == "command_execution" and item.get("exit_code") == 0:
            blocked = False  # a subsequent command really ran; do not reject a recovered session
    return blocked


LIMIT_RE = re.compile(r"usage limit|rate limit|quota|limit reached|out of credits|try again at|hit your (?:[\w-]+\s+){0,4}limit|resets? (?:at\s+)?\d", re.I)

# Media files agents must not create or edit themselves (ASSET_RULES): only extracted or NodeCanvas assets.
MEDIA_EXT = {".png", ".jpg", ".jpeg", ".tga", ".psd", ".bmp", ".gif", ".tif", ".tiff", ".exr", ".hdr", ".svg", ".webp",
             ".wav", ".mp3", ".ogg", ".aif", ".aiff", ".flac", ".m4a", ".ttf", ".otf", ".fbx", ".obj", ".blend", ".dae"}


def _is_media(path: str) -> bool:
    """Media file itself (.meta excluded: Unity rewrites/creates those for original assets on import)."""
    return Path(path.strip().strip('"').replace("\\", "/")).suffix.lower() in MEDIA_EXT


def _upsert_section(text: str, section: str) -> str:
    """Append a '## …' rules section, or replace an older copy of it up to the next '## ' heading."""
    marker = section.splitlines()[0]
    if marker not in text:
        return text.rstrip() + "\n\n" + section
    start = text.index(marker)
    nxt = text.find("\n## ", start + len(marker))
    return text[:start] + section.rstrip() + "\n" + (text[nxt:] if nxt >= 0 else "")


def _json_object(text: str) -> dict | None:
    """The JSON object a text-only agent returned (fenced ```json block or the outermost braces)."""
    text = text or ""
    cands = list(reversed(re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)))
    if "{" in text:
        cands.append(text[text.find("{"):text.rfind("}") + 1])
    for cand in cands:
        try:
            d = json.loads(cand)
        except ValueError:
            continue
        if isinstance(d, dict):
            return d
    return None


def _agent_error(out: str) -> str:
    """The human-readable error an agent CLI printed (JSON event or plain text), shortened."""
    msgs = re.findall(r'"message"\s*:\s*"((?:[^"\\]|\\.)*)"', out)
    text = msgs[-1].encode("utf-8").decode("unicode_escape", "replace").encode("latin-1", "replace").decode("utf-8", "replace") \
        if msgs else out[-400:]
    return text.strip()[:400]


class Studio:
    def __init__(self, ws: Path):
        self.ws = Path(ws)
        self.dir = self.ws / "build"
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / "logs").mkdir(exist_ok=True)
        self.lock = threading.RLock()
        self.thread: threading.Thread | None = None
        self.proc: subprocess.Popen | None = None
        self.stop_flag = threading.Event()
        self.activity = ""
        self.state = self._load()
        if self.state.get("status") in ("running", "stopping"):  # server restarted mid-run
            self.state["status"] = "paused"
            self._save()

    @property
    def project(self) -> Path:
        """The Unity project the agents build. Default workspace/<job>/build/project; the producer can pick a folder."""
        p = self.state.get("project_dir") if hasattr(self, "state") else None
        return Path(p) if p else self.dir / "project"

    def suggested_dir(self) -> str:
        name = None
        try:
            name = json.loads((self.ws / "kit.json").read_text(encoding="utf-8")).get("app", {}).get("app_name")
        except (OSError, ValueError):
            pass
        name = re.sub(r"[^A-Za-z0-9]+", "", name or self.ws.name.title()) or "Game"
        root = Path(self.ws.resolve().anchor or Path.home()) / "UnityProjects"
        cand, i = root / name, 2
        while cand.exists() and cand != self.project and any(cand.iterdir()):
            cand, i = root / f"{name}{i}", i + 1
        return str(cand)

    def set_project_dir(self, path: str) -> Path:
        """Choose where the Unity project lives. An existing build project is moved there."""
        target = Path(str(path).strip().strip('"'))
        if not target.is_absolute():
            raise StudioError("Hãy nhập đường dẫn đầy đủ, ví dụ D:\\UnityProjects\\KittyJam")
        target = target.resolve()
        cur = self.project.resolve()
        if target == cur:
            return target
        if self.thread and self.thread.is_alive():
            raise StudioError("Dừng studio trước khi đổi nơi lưu project")
        if target.exists() and (not target.is_dir() or any(target.iterdir())):
            raise StudioError(f"Thư mục {target} đã có nội dung: chọn thư mục trống hoặc tên mới")
        if cur in target.parents:
            raise StudioError("Không đặt project mới bên trong project cũ")
        if cur.is_dir():
            if unity_run.editor_open(cur):
                raise StudioError("Project đang mở trong Unity: đóng Unity rồi đổi nơi lưu")
            if target.exists():
                target.rmdir()
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(cur), str(target))
            for k in ("claude", "tester", "gpt"):  # agent sessions are tied to the old folder
                self.state["sessions"].pop(k, None)
            self.chat("system", f"📁 Đã chuyển project sang {target}")
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
        self.state["project_dir"] = str(target)
        self._save()
        return target

    def open_in_unity(self) -> str:
        if not self.project.is_dir():
            raise StudioError("Project chưa được tạo")
        if self.proc is not None and self.activity.startswith("Unity"):
            raise StudioError("Unity đang chạy kiểm tra ở chế độ nền: đợi bước này xong rồi mở")
        try:
            return unity_run.open_editor(self.project, self._unity_editor())
        except RuntimeError as e:
            raise StudioError(str(e))

    # ---------- persistence
    def _load(self) -> dict:
        f = self.dir / "studio.json"
        try:
            st = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st = {"status": "new", "plan": [], "task": None, "round": 0, "goal": "", "sessions": {},
                  "pending": None, "phase": "setup"}
        st["settings"] = {**DEFAULT_SETTINGS, **st.get("settings", {})}
        return st

    def _save(self) -> None:
        with self.lock:
            tmp = self.dir / "studio.json.tmp"
            tmp.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")
            for attempt in range(8):  # Windows: replace fails while a reader (UI poll, antivirus) holds the file
                try:
                    tmp.replace(self.dir / "studio.json")
                    break
                except PermissionError:
                    if attempt == 7:
                        raise
                    time.sleep(0.05 * (attempt + 1))

    def chat(self, role: str, text: str, kind: str = "text", **data) -> dict:
        msg = {"id": uuid.uuid4().hex[:10], "ts": time.time(), "role": role, "kind": kind, "text": text}
        if data:
            msg["data"] = data
        with self.lock, (self.dir / "chat.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps(msg, ensure_ascii=False) + "\n")
        return msg

    def messages(self, since: int = 0) -> list[dict]:
        f = self.dir / "chat.jsonl"
        if not f.exists():
            return []
        rows = []
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines()):
            if i >= since and line.strip():
                try:
                    rows.append({"n": i, **json.loads(line)})
                except ValueError:
                    pass
        return rows

    def snapshot(self, since: int = 0) -> dict:
        with self.lock:
            st = json.loads(json.dumps(self.state))
        st["running"] = bool(self.thread and self.thread.is_alive())
        st["activity"] = self.activity if st["running"] else ""
        st["agents"] = agents_status()
        st["unity_editor"] = str(self._unity_editor() or "")
        st["project_dir"] = str(self.project)
        st["project_exists"] = self.project.is_dir()
        st["suggested_dir"] = self.suggested_dir() if not self.project.is_dir() else ""
        st["unity_open"] = self.project.is_dir() and (self.project / "Temp" / "UnityLockfile").exists()
        st["unity_live"] = st["unity_open"] and unity_run.bridge_alive(self.project)
        st["messages"] = self.messages(since)
        st["stages"] = STAGES
        try:
            st["coverage"] = json.loads((self.dir / "coverage.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st["coverage"] = None
        st["build_targets"] = unity_run.build_targets(self._unity_editor())
        st["sources"] = self._sources_coverage()
        lf = self.dir / "lessons.md"
        st["lessons"] = [x[2:] for x in lf.read_text(encoding="utf-8").splitlines() if x.startswith("- ")][-30:] if lf.exists() else []
        try:
            st["ingredient_requests"] = json.loads((self.dir / "ingredient_requests.json").read_text(encoding="utf-8"))[-15:]
        except (OSError, ValueError):
            st["ingredient_requests"] = []
        try:
            st["fidelity"] = json.loads((self.dir / "fidelity.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st["fidelity"] = None
        try:
            st["asset_requests"] = json.loads((self.dir / "asset_requests.json").read_text(encoding="utf-8"))[-20:]
        except (OSError, ValueError):
            st["asset_requests"] = []
        try:
            st["ref_matches"] = json.loads((self.dir / "ref_matches.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            st["ref_matches"] = {}
        st["commits"] = []
        if (self.project / ".git").is_dir():
            for line in self._git("log", "--pretty=%h\x1f%s\x1f%ct", "-n", "20").splitlines():
                parts = line.split("\x1f")
                if len(parts) == 3:
                    st["commits"].append({"sha": parts[0], "msg": parts[1], "ts": int(parts[2])})
        return st

    # ---------- human actions
    def start(self, goal: str, settings: dict | None = None) -> None:
        with self.lock:
            if self.thread and self.thread.is_alive():
                raise StudioError("Studio đang chạy")
            if settings:
                self.state["settings"].update({k: v for k, v in settings.items() if k in DEFAULT_SETTINGS})
            if goal.strip():
                self.state["goal"] = goal.strip()
                self.chat("human", goal.strip(), kind="goal")
            self.state["status"] = "running"
            task = self._current()
            if task and task.pop("auto_recovery_exhausted", False):
                task["recovery_cycles"] = 0
                task["recovery_until"] = self.state.get("round", 0) + max(1, int(self.state["settings"]["max_rounds"]))
            self._save()
        self._spawn()

    def resume(self) -> None:
        with self.lock:
            if self.thread and self.thread.is_alive():
                return
            if self.state.get("pending"):
                raise StudioError("Đang chờ bạn trả lời câu hỏi")
            self.state["status"] = "running"
            task = self._current()
            if task and task.pop("auto_recovery_exhausted", False):
                task["recovery_cycles"] = 0
                task["recovery_until"] = self.state.get("round", 0) + max(1, int(self.state["settings"]["max_rounds"]))
            self._save()
        self._spawn()

    def pause(self) -> None:
        self.stop_flag.set()
        with self.lock:
            if self.thread and self.thread.is_alive():
                self.state["status"] = "stopping"
                self.chat("system", "⏸ Sẽ dừng sau bước hiện tại.")
            self._save()

    def stop(self) -> None:
        self.stop_flag.set()
        p = self.proc
        if p and p.poll() is None:
            subprocess.run(["taskkill", "/PID", str(p.pid), "/T", "/F"], capture_output=True) if os.name == "nt" \
                else p.kill()
        with self.lock:
            self.state["status"] = "paused"
            self._save()
        self.chat("system", "⏹ Đã dừng. Bấm ▶ Tiếp tục để chạy tiếp từ bước đang dở.")

    def message(self, text: str) -> None:
        self.chat("human", text)
        with self.lock:
            self.state.setdefault("inbox", []).append(text)
            self._save()

    def answer(self, decision_id: str, choice: str, text: str = "") -> None:
        with self.lock:
            pend = self.state.get("pending")
            if not pend or pend.get("id") != decision_id:
                raise StudioError("Câu hỏi này đã được trả lời hoặc không còn hiệu lực")
            ans = (choice or "").strip()
            if text.strip():
                ans = f"{ans} — {text.strip()}" if ans else text.strip()
            if not ans:
                raise StudioError("Chọn một phương án hoặc viết câu trả lời")
            pend["answer"] = ans
            self.state.setdefault("answers", []).append(pend)
            self.state["pending"] = None
            self.state["last_answer"] = pend
            self.state["status"] = "running"
            self._save()
        self.chat("human", ans, kind="answer", question=pend.get("question"))
        (self.dir / "pending_question.json").unlink(missing_ok=True)
        self._spawn()

    def reset(self) -> None:
        if self.thread and self.thread.is_alive():
            raise StudioError("Dừng studio trước khi làm lại")
        shutil.rmtree(self.dir / "logs", ignore_errors=True)
        for n in ("studio.json", "chat.jsonl", "pending_question.json"):
            (self.dir / n).unlink(missing_ok=True)
        (self.dir / "logs").mkdir(exist_ok=True)
        keep = self.state.get("project_dir")
        self.state = self._load()
        if keep:
            self.state["project_dir"] = keep
        self._save()

    # ---------- loop
    def _spawn(self) -> None:
        self.stop_flag.clear()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _ask(self, question: str, options: list[str], source: str, why: str = "", **extra) -> None:
        pend = {"id": uuid.uuid4().hex[:10], "from": source, "question": question, "options": options, "why": why,
                **extra}
        with self.lock:
            self.state["pending"] = pend
            self.state["status"] = "waiting_human"
            self._save()
        self.chat({"gpt": "gpt", "claude": "claude"}.get(source, "system"), question, kind="decision", **pend)

    def _run(self) -> None:
        try:
            while not self.stop_flag.is_set():
                if not self._step():
                    break
            with self.lock:
                if self.state["status"] in ("running", "stopping"):
                    self.state["status"] = "paused"
                self._save()
        except SandboxSetupError as e:
            with self.lock:
                self.state["status"] = "paused"
                self.state["error"] = str(e)
                self._save()
            self.chat("system", f"Môi trường agent bị chặn; chưa có kết quả thực thi hợp lệ.\n\n{e}\n\n"
                      "Đã tạm dừng để giữ code/test đang dở. Sửa lỗi sandbox rồi bấm Tiếp tục; không tự hạ quyền bảo vệ, "
                      "không coi đây là test đạt hay gọi lại PM để sửa gameplay.", kind="report")
        except QuotaError as e:  # not a failure: wait for the plan quota to reset, then ▶ continues the same step
            with self.lock:
                self.state["status"] = "paused"
                self.state["error"] = ""
                self._save()
            self.chat("system", f"⏳ {e}\n\nStudio tạm dừng. Khi có lượt trở lại, bấm **▶ Tiếp tục** để chạy tiếp đúng bước đang dở.",
                      kind="quota")
        except Exception as e:  # keep the error visible in the chat
            if self.stop_flag.is_set():  # killed on purpose by ⏹
                return
            import traceback
            (self.dir / "logs" / "error.txt").write_text(traceback.format_exc(), encoding="utf-8")
            with self.lock:
                self.state["status"] = "error"
                self.state["error"] = str(e)[:800]
                self._save()
            self.chat("system", f"❌ Lỗi: {e}", kind="error")

    def _step(self) -> bool:
        """One unit of work. Returns False when the loop must stop (waiting for a human, done, stopped)."""
        st = self.state
        phase = st.get("phase", "setup")
        if st.get("pending"):
            return False
        if phase == "setup":
            self._setup_project()
            st["phase"] = "plan"
            self._save()
            return True
        if phase == "plan":
            return self._make_plan()
        if phase == "plan_review":  # human answered the plan card
            ans = (st.pop("last_answer", None) or {}).get("answer", "")
            if ans.lower().startswith("duyệt"):
                st["phase"] = "work"
                if " — " in ans:
                    st.setdefault("inbox", []).append("Ghi chú của producer khi duyệt kế hoạch: " + ans.split(" — ", 1)[1])
                self.chat("system", "✅ Kế hoạch đã được duyệt, cả đội bắt đầu làm nhé!")
            else:
                st["phase"] = "plan"
                st.setdefault("inbox", []).append(f"Producer yêu cầu sửa kế hoạch: {ans}")
            self._save()
            return True
        if phase == "work":
            return self._work()
        if phase == "done":
            la = st.get("last_answer") or {}
            if la.get("decision_kind") == "coverage":
                st.pop("last_answer", None)
                if la.get("answer", "").startswith("Lập thêm"):
                    from .ingredients import coverage
                    st.setdefault("inbox", []).append(
                        "Producer yêu cầu lập thêm task để dùng hết nguyên liệu còn thiếu và làm các màn hình giống y chang "
                        "ảnh tham chiếu:\n" + coverage_text(coverage(self.ws, self.dir), limit=20))
                    st["coverage_asked"] = False
            if st.get("inbox"):  # new requests from the producer after the plan was finished → plan the next batch
                st["phase"] = "plan"
                self._save()
                return True
            return False
        return False

    # ---------- setup
    def _setup_project(self) -> None:
        src = self.ws / "unity_project" / "ExportedProject"
        if not self.project.exists():
            if not src.is_dir():
                raise StudioError("Chưa có Unity project (AssetRipper) để làm nền")
            self.chat("system", "📁 Đang tạo project làm game (bản sao project Unity đã tách + git)…")
            shutil.copytree(src, self.project, ignore=shutil.ignore_patterns("Library", "Temp", "Logs", "obj",
                                                                              "UserSettings"))
        self._sync_docs()
        self._ensure_harness()
        self._sync_agent_rules()
        if not (self.project / ".gitignore").exists():
            (self.project / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
        if not (self.project / ".git").is_dir():
            self._git("init", "-q")
            self._git("add", "-A")
            self._git("commit", "-q", "-m", "baseline: project tách từ APK (ConvertGame)")
            self.chat("system", f"📁 Project: {self.project} (git, commit gốc 'baseline').")

    def _sync_docs(self) -> None:
        """Copy the latest docs (GDD, rule spec, feel, kit, producer brief…) into the project for both agents."""
        docs = self.project / "Docs" / "ConvertGame"
        docs.mkdir(parents=True, exist_ok=True)
        for src, dst in CONTEXT_DOCS.items():
            if (self.ws / src).exists():
                shutil.copyfile(self.ws / src, docs / dst)
        for heavy in HEAVY_DOCS:
            (docs / heavy).unlink(missing_ok=True)
        from .brief import context_pack
        (docs / "context_pack.md").write_text(context_pack(self.ws), encoding="utf-8")
        from .sources import markdown as sources_markdown
        (docs / "sources.md").write_text(sources_markdown(self.ws), encoding="utf-8")
        self._sync_references(docs)
        self.state["skills"] = self._install_skills()
        self._sync_agent_rules()

    def _sync_references(self, docs: Path) -> None:
        """Reference screens of the original (from gameplay videos), the ingredient list and NodeCanvas assets."""
        from .ingredients import inventory_markdown
        from .screens import reference_markdown
        from .visual_audit import asset_sheets
        manifest = self.ws / "manifest.json"
        sheets = self.dir / "visual_assets"
        index = sheets / "index.json"
        if manifest.exists():
            if not index.exists() or index.stat().st_mtime < manifest.stat().st_mtime:
                asset_sheets(self.ws, sheets)
            shutil.copytree(sheets, docs / "visual_assets", dirs_exist_ok=True)
            (docs / "visual_reconstruction.md").write_text(
                "# Visual reconstruction evidence\n\n"
                "Read skill unity-visual-reconstruction. Reference images are in reference/. "
                "Original sprite/texture contact sheets: visual_assets/assets_XX.jpg; "
                "visual_assets/index.json maps manifest ids to exact source paths. "
                "Search the index before opening only the relevant sheet. These thumbnails "
                "do not replace prefab/mesh/material/GUID inspection. Restore camera and world-space "
                "board as well as Canvas UI. Tester captures same level/state as ref_XX; "
                "PM reviews current comparison sheets, not only historical similarity scores.\n",
                encoding="utf-8")
        uiref = (json.loads((self.ws / "ui_reference.json").read_text(encoding="utf-8"))
                 if (self.ws / "ui_reference.json").exists() else {})
        refs = uiref.get("screens", [])
        rdir = docs / "reference"
        if refs:
            rdir.mkdir(exist_ok=True)
            for r in refs:
                src = self.ws / "videos" / r["video_dir"]
                shutil.copyfile(src / r["file"], rdir / f"{r['id']}.jpg")
                for i, st in enumerate(r.get("states", [])[:3], 2):
                    if (src / st).exists():
                        shutil.copyfile(src / st, rdir / f"{r['id']}_s{i}.jpg")
            (docs / "reference.md").write_text(
                reference_markdown(refs, version_warning=bool(uiref.get("version_warning"))), encoding="utf-8")
        (docs / "ingredients.md").write_text(inventory_markdown(self.ws), encoding="utf-8")
        from .fidelity import feel_checklist, video_analysis_doc
        (docs / "feel_checklist.md").write_text(feel_checklist(self.ws), encoding="utf-8")
        va = video_analysis_doc(self.ws)
        if va:
            (docs / "video_analysis.md").write_text(va, encoding="utf-8")
        regen = self.ws / "output" / "regenerated"
        if regen.is_dir() and any(regen.glob("*.png")):
            dst = self.project / "Assets" / "ConvertGame" / "Regenerated"
            dst.mkdir(parents=True, exist_ok=True)
            for f in regen.glob("*.png"):
                if not (dst / f.name).exists():
                    shutil.copyfile(f, dst / f.name)

    def _sync_agent_rules(self) -> None:
        """Upgrade generated role instructions also for projects created before fallback existed."""
        for name in ("CLAUDE.md", "AGENTS.md"):
            path = self.project / name
            if not path.parent.is_dir():
                continue
            text = path.read_text(encoding="utf-8") if path.exists() else DEV_RULES
            text = text.replace("Developer là Claude Code; bạn (ChatGPT) là PM/reviewer, chỉ đọc",
                                "Bạn là developer (Claude Code hoặc Codex khi thay thế Claude)")
            marker = "## Vai trò theo lượt chạy (ConvertGame Studio)"
            if marker not in text:
                text = text.rstrip() + "\n\n" + AGENT_ROLES
            if "studio-task-workflow/SKILL.md" not in text:
                text += ("\nĐọc `.claude/skills/studio-task-workflow/SKILL.md` trước mỗi task/handoff để áp dụng đúng vai trò. "
                         "Codex có bản tương ứng tại `.agents/skills/`. Chỉ đọc skill và reference phù hợp với task.\n")
            if "## Báo cáo tình hình và lý do (ConvertGame Studio)" not in text:
                text += "\n" + REPORT_RULES
            marker = "## Giao tiếp thân thiện (ConvertGame Studio)"
            if marker not in text:
                text += "\n" + comm_rules()
            else:  # keep the section current (rules change between versions): replace up to the next "## " heading
                start = text.index(marker)
                nxt = text.find("\n## ", start + len(marker))
                text = text[:start] + comm_rules().rstrip() + "\n" + (text[nxt:] if nxt >= 0 else "")
            if "## Phối hợp tự xử lý vấn đề (ConvertGame Studio)" not in text:
                text += "\n" + COLLAB_RULES
            if "## Tester dự phòng khi Claude hết quota (ConvertGame Studio)" not in text:
                text += "\n" + TESTER_FALLBACK_RULE
            for section in (PROVIDER_FALLBACK_RULE, LARGE_TASK_RULES, ASSET_RULES, ORIGINAL_UI_RULES):  # kept current like the communication section
                text = _upsert_section(text, section)
            if not path.exists() or text != path.read_text(encoding="utf-8"):
                path.write_text(text, encoding="utf-8")

    def _ensure_harness(self) -> None:
        unity_run.install_harness(self.project)

    def _install_skills(self) -> list[str]:
        """Agent skills (SKILL.md folders) for the dev and tester: built-in playbooks + anything the user drops into
        <ConvertGame>/skills/. Install equivalent bundles in each provider's native discovery directory."""
        names = set()
        for base in (Path(__file__).parent / "playbooks", ROOT / "skills"):
            if not base.is_dir():
                continue
            for skill in sorted(base.glob("*/SKILL.md")):
                for provider in (".claude", ".agents"):
                    target = self.project / provider / "skills" / skill.parent.name
                    shutil.copytree(skill.parent, target, dirs_exist_ok=True)
                names.add(skill.parent.name)
        return sorted(names)

    def _stage(self, task: dict, stage: str) -> None:
        task["stage"] = stage
        self._save()

    def _git(self, *args: str) -> str:
        env = {**os.environ, "GIT_AUTHOR_NAME": "ConvertGame Studio", "GIT_AUTHOR_EMAIL": "studio@convertgame.local",
               "GIT_COMMITTER_NAME": "ConvertGame Studio", "GIT_COMMITTER_EMAIL": "studio@convertgame.local"}
        r = subprocess.run(["git", "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", *args], cwd=self.project,
                           capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
        return (r.stdout or "") + (r.stderr or "")

    # ---------- plan
    def _inbox(self) -> str:
        with self.lock:
            msgs = self.state.pop("inbox", [])
            self._save()
        return ("\n\nTin nhắn mới từ producer (con người), phải tôn trọng:\n- " + "\n- ".join(msgs)) if msgs else ""

    def _make_plan(self) -> bool:
        st = self.state
        if self.project.is_dir():
            self._sync_docs()
        self.chat("system", "🤖 ChatGPT đang đọc tài liệu game và lên kế hoạch…")
        answers = "\n".join(f"- {a['question']} → {a['answer']}" for a in st.get("answers", []))
        prompt = (f"{PM_ROLE}\n\nMục tiêu của producer: {st.get('goal') or 'Làm lại game giống bản gốc, chơi được từ đầu đến cuối.'}"
                  f"\n\nĐọc Docs/ConvertGame/context_pack.md (đủ để lập kế hoạch); chỉ tra thêm đoạn cụ thể khi cần. "
                  "Không cần đọc code ở bước này. Mục tiêu: BẢN SAO Y CHANG game gốc (đọc skill faithful-clone). Mọi luật trong "
                  "rules_spec/brief phải có task và test R<id>_…; mọi thông số trong feel_checklist.md và khoảnh khắc feel trong "
                  "video_analysis.md phải được copy (task + test FEEL_…). Trong task lớn cuối phải có các mốc: (1) QA toàn bộ theo skill "
                  "complete-game-qa (bot chơi hết màn, thắng/thua/chơi lại, lưu tiến trình sau khi mở lại, mọi popup, cài đặt "
                  "âm thanh/rung, đa ngôn ngữ, không lỗi runtime, hiệu năng); (2) chuẩn bị bản phát hành (tên, package, icon, "
                  "hướng màn hình theo brief; studio tự build bản chơi thử). Bắt buộc DÙNG HẾT NGUYÊN LIỆU và làm GIAO DIỆN GIỐNG Y CHANG bản gốc: "
                  "mỗi màn hình tham chiếu trong Docs/ConvertGame/reference.md (ref_XX, ảnh trong reference/) phải thuộc ít nhất "
                  "một task có tiêu chí 'giống ref_XX'; mọi nhóm trong ingredients.md (âm thanh, VFX, animation, chữ UI/đa ngôn ngữ, "
                  "font, level, bảng màu) phải có task dùng tới. TASK LỚN: trả về MỘT task lớn cho toàn bộ phạm vi đã duyệt "
                  "(goal liệt kê milestone đánh số; acceptance gom đủ tiêu chí của mọi milestone). Chỉ thêm task riêng cho phần cần "
                  "producer duyệt (quảng cáo/IAP). Không chia task nhỏ để review từng chỉnh sửa: mỗi lần review tốn thời gian; "
                  "Dev/Tester tự kiểm sau mỗi milestone, PM review một lần khi xong cả task. Không cắt acceptance để task trông ngắn. "
                  "Thứ tự milestone: core loop chơi được trước, rồi level, UI, feel, âm thanh, kiếm tiền "
                  "(nếu producer đồng ý). NGUỒN BẮT BUỘC: đọc Docs/ConvertGame/sources.md; mỗi id trong đó (asset:…, K…, R…, feel, "
                  "GDD-…, code, nodecanvas, ref_XX, video) phải nằm trong `sources` của ít nhất một task, và goal/acceptance của task "
                  "đó phải làm đúng nội dung nguồn. Không bỏ nguồn nào; nguồn nào cần producer quyết định thì hỏi trong `questions`. "
                  "Câu hỏi cần producer quyết định đưa vào `questions` (có phương án)."
                  + (f"\n\nQuyết định trước đó của producer:\n{answers}" if answers else "") + self._inbox())
        finished = [t for t in st.get("plan", []) if t["status"] in ("done", "skipped")]
        if finished:
            prompt += "\n\nCác task đã xong trước đó (không lặp lại):\n" + "\n".join(
                f"- {t['id']}. {t['title']} [{t['status']}]" for t in finished)
        out = self._gpt(prompt, PLAN_SCHEMA, "plan")
        start = max([t["id"] for t in finished] or [0])
        tasks = [{"id": start + i + 1, "status": "todo", **t} for i, t in enumerate(out.get("tasks", []))]
        st["plan"] = finished + tasks
        st["plan_summary"] = out.get("summary", "")
        st["task"] = None
        self._save()
        if st["settings"].get("large_tasks", True) and len(tasks) > 1:
            self.batch_remaining_tasks()  # small tasks cost a full Tester + Unity + PM review round each
            tasks = [t for t in st["plan"] if t["status"] == "todo"]
        self._ensure_sources()
        text = out.get("summary", "") + "\n\n" + "\n".join(
            f"{t['id']}. **{t['title']}**: {t['goal']}" for t in tasks)
        self.chat("gpt", text, kind="plan", tasks=tasks)
        for q in out.get("questions", [])[:5]:
            st.setdefault("open_questions", []).append(q)
        qs = st.pop("open_questions", [])
        self._save()
        extra = ("\n\nChatGPT cũng hỏi:\n" + "\n".join(f"- {q['question']} ({' / '.join(q['options'])})" for q in qs)
                 ) if qs else ""
        st["phase"] = "plan_review"
        self._ask("Duyệt kế hoạch này?" + extra, ["Duyệt", "Sửa kế hoạch"], "system",
                  why="Kế hoạch quyết định phạm vi công việc. Nếu có câu hỏi của ChatGPT, trả lời trong ô ghi chú.")
        return False

    # ---------- work loop
    def _current(self) -> dict | None:
        for t in self.state["plan"]:
            if t["status"] in ("todo", "doing"):
                return t
        return None

    def _work(self) -> bool:
        st = self.state
        if not st.get("sources_checked"):
            self._ensure_sources()
            st["sources_checked"] = True
        task = self._current()
        if not task:
            if not self._visual_delivery_ready():
                return self.state.get("status") == "running"
            st["phase"] = "done"
            st["status"] = "done"
            self._save()
            self.chat("system", "🎉 Đã xong mọi task trong kế hoạch. Bạn có thể nhắn yêu cầu mới rồi bấm ▶ để lên kế hoạch tiếp.",
                      kind="done")
            from .ingredients import coverage
            cov = coverage(self.ws, self.dir)
            gaps = {k: v for k, v in cov.items() if not k.startswith("_") and v["used"] < v["total"]}
            if gaps and not st.get("coverage_asked"):
                st["coverage_asked"] = True
                self._save()
                self._ask("Kế hoạch đã xong nhưng còn nguyên liệu chưa dùng / màn hình chưa giống bản gốc "
                          f"(độ phủ {cov['_overall']}%):\n{coverage_text(cov)}\n\nLập thêm task để dùng nốt?",
                          ["Lập thêm task", "Đủ rồi"], "system", decision_kind="coverage")
            return False
        last = st.pop("last_answer", None)
        if task["status"] == "todo":
            if st["settings"].get("confirm_each_task") and not task.get("confirmed"):
                task["confirmed"] = True
                self._save()
                self._ask(f"Bắt đầu task {task['id']}: {task['title']}?", ["Bắt đầu", "Bỏ qua task này"], "system",
                          task=task["id"])
                return False
            if last and last.get("answer", "").startswith("Bỏ qua") and last.get("task") == task["id"]:
                task["status"] = "skipped"
                self._save()
                self.chat("system", f"⏭ Bỏ qua task {task['id']}.")
                return True
            task["status"] = "doing"
            st["round"] = 0
            st["sessions"].pop("claude", None)
            for k in ("tester", "claude_ctx", "tester_ctx", "claude_cost", "tester_cost"):
                st["sessions"].pop(k, None)
            task["rounds"] = []
            task["cost"] = 0
            self._stage(task, "prompt")
            self.chat("system", f"▶ Task {task['id']}/{len(st['plan'])}: {task['title']}", kind="task", task=task["id"])
            return self._dev(task, self._task_prompt(task))
        # task is "doing": we came back after a human decision (or a pause)
        if not task.get("prompt"):  # stopped (error, quota) before the PM wrote the instruction
            return self._dev(task, self._task_prompt(task))
        if last:
            note = f"Producer đã quyết định: {last.get('question')} → {last.get('answer')}"
            if last.get("decision_kind") == "max_rounds":
                a = last.get("answer", "")
                if a.startswith("Chấp nhận"):
                    return self._accept(task, "Producer chấp nhận kết quả hiện tại.")
                if a.startswith("Bỏ qua"):
                    task["status"] = "skipped"
                    self._save()
                    return True
                if a.startswith("Dừng"):
                    return False
                st["round"] = 0
            return self._dev(task, note + self._inbox(), resume=True)
        return self._dev(task, "Tiếp tục task đang dở; xem lại yêu cầu ở trên." + self._inbox(), resume=True)

    def _task_prompt(self, task: dict) -> str:
        self._stage(task, "prompt")
        skill = (Path(__file__).parent / "playbooks/studio-prompt-writer/SKILL.md").read_text(encoding="utf-8")
        out = self._gpt(
            skill + "\n\nApproved PM task (data):\n" + json.dumps(
                {k: task.get(k) for k in ("id", "title", "goal", "acceptance", "sources")}, ensure_ascii=False)
            + self._inbox() + self._lessons_text(limit=4)
            + "\nReturn prompt_for_dev, done_when, complexity, note_to_producer. "
              "All needed task data is supplied; do not read files or call tools in this turn.",
            PROMPT_SCHEMA, f"promptwriter_task{task['id']}")
        task["done_when"] = list(dict.fromkeys(task["acceptance"] + list(out.get("done_when") or [])[:12]))
        task["complexity"] = "hard" if task.get("batched") else (out.get("complexity") or "normal")
        if (out.get("note_to_producer") or "").strip():
            self.chat("promptwriter", out["note_to_producer"].strip(), kind="note", task=task["id"])
        # Authoritative task/acceptance data is attached once, outside model compression.
        prompt = (out["prompt_for_dev"] + "\n\nMục tiêu PM: " + task["goal"]
                  + "\n\n" + self._task_block(task, "implement"))
        prompt += self._specialists(task)
        if self._visual_task(task):
            prompt += "\nĐọc skill unity-visual-reconstruction; lập bảng element → prefab/asset/GUID → bố cục trước khi sửa giao diện."
        task["prompt"] = prompt
        self._save()
        task["prompt_author"] = "promptwriter"
        self._save()
        self.chat("promptwriter", prompt, kind="prompt", task=task["id"])
        return prompt

    @staticmethod
    def _visual_task(task: dict) -> bool:
        text = " ".join(str(task.get(k, "")) for k in ("title", "goal", "acceptance"))
        return bool(re.search(r"(?i)(ref_\d+|\bUI\b|giao diện|bố cục|layout|safe area)", text))

    @staticmethod
    def _visual_findings(task: dict, review: dict, pairs: list[dict]) -> list[dict]:
        if not Studio._visual_task(task):
            return []
        status = review.get("visual_review", "unverified")
        captured = {p.get("ref") for p in pairs if p.get("named")}
        required = set(task.get("reference_ids") or [])
        differences = list(review.get("visual_differences") or [])
        for pair in pairs:
            if pair.get("named") and (pair.get("visual_audit") or {}).get("aspect_error", 0) > .02:
                differences.append(f"{pair.get('ref')}: tỷ lệ ảnh chụp khác ảnh gốc; chụp lại đúng viewport trước khi nghiệm thu.")
        if status == "match" and captured and required <= captured and not differences:
            return []
        reasons = differences or [
            "Chưa có ảnh cùng màn/trạng thái được đặt tên ref_XX và PM xác nhận bố cục/asset khớp bản gốc."]
        return [{"at": "visual reference", "severity": "blocking", "rule": "producer: giao diện giống bản gốc",
                 "want": str(x)} for x in reasons]

    def queue_visual_reconstruction(self, refresh: bool = False) -> None:
        """Queue authorized technical restoration without resetting accepted gameplay."""
        path = self.ws / "ui_reference.json"
        refs = json.loads(path.read_text(encoding="utf-8")).get("screens", []) if path.exists() else []
        if not refs:
            raise StudioError("Chưa có ảnh tham chiếu gốc để khôi phục giao diện.")
        with self.lock:
            if any(t.get("visual_delivery") and (not refresh or t.get("status") in {"todo", "doing"})
                   for t in self.state["plan"]):
                return
            task = {"id": max((t["id"] for t in self.state["plan"]), default=0) + 1,
                    "title": "Khôi phục giao diện đúng game gốc — nghiệm thu hình ảnh",
                    "goal": "Khôi phục camera, bàn chơi, bố cục và đúng asset gốc; giữ gameplay đã đạt. "
                            "Đọc unity-visual-reconstruction, visual_reconstruction.md và contact sheets. "
                            "Các sai lệch kế thừa nằm trong phạm vi task này, không được trì hoãn thành góp ý.",
                    "acceptance": [
                        "Lập bảng element → bbox chuẩn hóa → prefab/asset/GUID → sai lệch và cách sửa; kiểm camera, material, sorting và Canvas.",
                        "Đúng asset gốc, hình dạng/vị trí/tỷ lệ bàn, giỏ, mèo, HUD, ô đệm, popup, font; không dùng placeholder hoặc screenshot làm nền gameplay.",
                        "Tester tái hiện đúng level/trạng thái và chụp ảnh cùng màn với từng reference: " + ", ".join(r["id"] for r in refs),
                        "PM đối chiếu ảnh hiện tại với gốc theo từng vùng; visual_review=match và không còn sai lệch bố cục/asset; thiếu bằng chứng phải ghi unverified.",
                        "Hồi quy gameplay đã đạt, input, safe area và màn hình dọc dài; compile/test xanh không thay thế nghiệm thu hình ảnh."],
                    "reference_ids": [r["id"] for r in refs], "visual_delivery": True, "status": "todo"}
            current = self._current()
            position = self.state["plan"].index(current) + 1 if current else len(self.state["plan"])
            self.state["plan"].insert(position, task)
            if self.state.get("phase") == "done":
                self.state["phase"] = "work"
            self._save()
        self.chat("system", "Đã thêm task khôi phục giao diện bắt buộc ngay sau task hiện tại. "
                  "Không báo hoàn tất game khi các màn gốc chưa được nghiệm thu hình ảnh.", kind="task", task=task["id"])

    def batch_remaining_tasks(self) -> None:
        """Combine unstarted authorized work, preserving all criteria and the active task."""
        with self.lock:
            candidates = [t for t in self.state["plan"] if t.get("status") == "todo"
                          and not re.search(r"(?i)(quảng cáo|\bIAP\b|producer duyệt)", t.get("title", ""))]
            if len(candidates) < 2:
                return
            first = candidates[0]
            merged = {"id": first["id"], "status": "todo", "batched": True,
                      "title": "Hoàn thiện toàn bộ game: giao diện gốc, tính năng, feel và QA",
                      "goal": "Làm trọn task lớn theo các milestone nội bộ bên dưới, tự kiểm sau mỗi mốc; "
                              "chỉ bàn giao Tester/PM khi toàn bộ phạm vi đã hoàn thành hoặc có blocker thật. "
                              "Không dừng sau một chỉnh sửa nhỏ để xin review. Giữ gameplay đã đạt.\n"
                              + "\n".join(f"{i}. {t['title']}: {t.get('goal', '')}" for i, t in enumerate(candidates, 1)),
                      "acceptance": [f"[{t['title']}] {a}" for t in candidates for a in t.get("acceptance", [])],
                      "source_tasks": json.loads(json.dumps(candidates)),
                      "reference_ids": sorted({r for t in candidates for r in t.get("reference_ids", [])}),
                      "sources": list(dict.fromkeys(x for t in candidates for x in t.get("sources", []))),
                      "visual_delivery": any(t.get("visual_delivery") for t in candidates)}
            selected = {t["id"] for t in candidates}
            plan = []
            for task in self.state["plan"]:
                if task is first:
                    plan.append(merged)
                elif task["id"] not in selected:
                    plan.append(task)
            self.state["plan"] = plan
            self._save()
        self.chat("system", "Đã gộp các task chưa bắt đầu thành một task lớn: "
                  + ", ".join(str(t["id"]) for t in candidates)
                  + ". Giữ nguyên mọi tiêu chí; task đang làm và bước cần duyệt quảng cáo/IAP được giữ riêng.", kind="plan")

    def _sources_coverage(self) -> dict | None:
        """Mandatory sources (sources.md) covered by the plan; cached a few seconds (the UI polls the snapshot)."""
        now = time.time()
        cache = getattr(self, "_src_cache", None)
        if cache and now - cache[0] < 20:
            return cache[1]
        try:
            from .sources import coverage
            cov = coverage(self.ws, self.state.get("plan") or [])
        except Exception:  # noqa: BLE001 - coverage is informative only
            cov = None
        self._src_cache = (now, cov)
        return cov

    def _ensure_sources(self) -> None:
        """Every prepared source must belong to a task: ids the PM left out go to the last open task."""
        from .sources import coverage
        plan = self.state.get("plan") or []
        cov = coverage(self.ws, plan)
        if not cov["missing"]:
            return
        open_tasks = [t for t in plan if t.get("status") in ("todo", "doing")
                      and not re.search(r"(?i)(quảng cáo|\bIAP\b|producer duyệt)", t.get("title", ""))]
        if not open_tasks:
            return
        target = open_tasks[-1]
        target["sources"] = list(dict.fromkeys((target.get("sources") or []) + cov["missing"]))
        self._src_cache = None
        self._save()
        shown = ", ".join(cov["missing"][:25]) + (" …" if len(cov["missing"]) > 25 else "")
        self.chat("system", f"**📚 Nguồn bắt buộc chưa có task: {len(cov['missing'])}/{cov['total']}**\n"
                  f"- Đã gắn vào task {target['id']} ({target['title'][:60]}): {shown}\n"
                  "- Dev phải đọc và làm đúng từng nguồn, Reviewer chặn duyệt nếu thiếu.", kind="plan")

    def _sources_review(self, task: dict, report: dict) -> str:
        ids = task.get("sources") or []
        if not ids:
            return ""
        used = self.parse_result(report.get("text", "")).get("sources_used") or []
        used = used if isinstance(used, list) else [used]
        used_ids = {re.split(r"[:\s]", str(u).strip().strip("`"), 1)[0] for u in used if str(u).strip()}
        missing = [i for i in ids if i not in used_ids]
        return ("\n\nNGUỒN BẮT BUỘC của task (Docs/ConvertGame/sources.md): " + ", ".join(ids)
                + ("\nDev CHƯA báo đã dùng: " + ", ".join(missing[:40]) if missing else "\nDev báo đã dùng đủ các nguồn.")
                + "\nKiểm tra code/scene có làm đúng nội dung từng nguồn (đọc đúng đoạn nguồn khi nghi ngờ). Nguồn chưa dùng, "
                  "làm khác nguồn, hoặc giá trị tự tính không có nguồn là finding blocking với rule `source:<id>`.")

    def _visual_delivery_ready(self) -> bool:
        if not (self.ws / "ui_reference.json").exists():
            return True
        refs = json.loads((self.ws / "ui_reference.json").read_text(encoding="utf-8")).get("screens", [])
        if not refs:
            return True
        delivery = next((t for t in reversed(self.state["plan"]) if t.get("visual_delivery")), None)
        if not delivery:
            self.queue_visual_reconstruction()
            return False
        if (delivery.get("status") == "done" and set(r["id"] for r in refs)
                <= set(delivery.get("visual_verified_refs") or [])):
            if delivery.get("commit") != self._git("rev-parse", "--short", "HEAD").strip():
                self.queue_visual_reconstruction(refresh=True)
                return False
            return True
        self.state["status"] = "paused"
        self.state["error"] = "Chưa thể bàn giao: nghiệm thu hình ảnh còn thiếu hoặc task visual bị bỏ qua."
        self._save()
        self.chat("system", self.state["error"], kind="report")
        return False

    def _task_block(self, task: dict, kind: str, do: str = "", prior: str = "") -> str:
        """TASK block of the studio protocol (skill studio-protocol)."""
        steps = [re.sub(r"^\d+[.)]\s*", "", x.strip(" -•\t")) for x in re.split(r"\n+", do or "") if x.strip()][:8]
        forbid = ["Assets/Editor/ConvertGameStudio/ (trừ Tester: Tests/)", "Docs/ConvertGame/ (chỉ đọc)", "khởi động/dừng Unity",
                  "git commit/push"] if kind != "test" else ["mọi file ngoài Assets/Editor/ConvertGameStudio/Tests/", "khởi động/dừng Unity"]
        scope = ["Assets/ (code game, prefab, scene)"] if kind != "test" else ["Assets/Editor/ConvertGameStudio/Tests/"]
        lines = ["```", "TASK", f"id:        task{task['id']}/r{max(1, self.state.get('round', 0) + 1)}",
                 f"attempt:   {1 + int(task.get('fresh_retries', 0))}", f"kind:      {kind}",
                 f"scope:     {scope}", f"forbid:    {forbid}", "do:"]
        lines += [f"  {i}. {x[:220]}" for i, x in enumerate(steps or ["Làm theo chỉ dẫn ở trên"], 1)]
        lines += ["done_when:"] + [f"  - {x}" for x in (task.get("done_when") or task.get("acceptance") or [])]
        if task.get("sources"):
            from .sources import task_sources_text
            lines += ["sources:   (bắt buộc: đọc từng nguồn, làm đúng như nguồn, ghi vào RESULT sources_used)"]
            lines += ["  " + x for x in task_sources_text(self.ws, task["sources"]).splitlines()]
        lines += [f"prior:     {prior or 'none'}", "return:    một khối RESULT ở cuối báo cáo", "```"]
        return "\n".join(lines)

    @staticmethod
    def parse_result(text: str) -> dict:
        """The RESULT block of a Dev/Tester report (empty dict when the agent did not send one)."""
        m = re.search(r"```\s*RESULT\s*\n(.*?)```", text or "", re.S) or re.search(r"(?m)^RESULT\s*\n((?:\w+:.*\n?|\s+-.*\n?)+)", text or "")
        if not m:
            return {}
        out: dict = {}
        key = None
        for line in m.group(1).splitlines():
            km = re.match(r"^(\w+):\s*(.*)$", line.strip())
            if km and not line.startswith((" ", "\t")):
                key, val = km.group(1).lower(), km.group(2).strip()
                if val.startswith("[") and val.endswith("]"):
                    out[key] = [x.strip().strip("'\"") for x in val[1:-1].split(",") if x.strip()]
                else:
                    out[key] = val
            elif key and line.strip().startswith("-"):
                cur = out.get(key)
                out[key] = (cur if isinstance(cur, list) else ([cur] if cur else [])) + [line.strip()[1:].strip()]
        return out

    def _lessons_text(self, limit: int = 12) -> str:
        f = self.dir / "lessons.md"
        if not f.exists():
            return ""
        rows = [x for x in f.read_text(encoding="utf-8").splitlines() if x.startswith("- ")][-limit:]
        return ("\n\nBài học đội đã gặp (Docs/ConvertGame/lessons.md), tránh lặp lại:\n" + "\n".join(rows)) if rows else ""

    def _add_lessons(self, task: dict, lines: list[str]) -> None:
        lines = [x.strip()[:300] for x in lines if x and x.strip() and x.strip().lower() not in ("none", "[]")]
        if not lines:
            return
        f = self.dir / "lessons.md"
        text = f.read_text(encoding="utf-8") if f.exists() else "# Bài học của đội build\n\n"
        for x in lines:
            row = f"- task {task['id']}: {x}"
            if row not in text:
                text += row + "\n"
        f.write_text(text, encoding="utf-8")
        if self.project.is_dir():
            (self.project / "Docs" / "ConvertGame").mkdir(parents=True, exist_ok=True)
            (self.project / "Docs" / "ConvertGame" / "lessons.md").write_text(text, encoding="utf-8")

    def _dev(self, task: dict, prompt: str, resume: bool = False, tester_note: str = "") -> bool:
        st = self.state
        if self.stop_flag.is_set():
            return False
        if resume and not st["sessions"].get("claude") and task.get("prompt"):
            # no Claude session to continue (stopped before it started): send the task instruction again
            prompt, resume = f"{task['prompt']}\n\n{prompt}", False
        st["round"] = st.get("round", 0) + 1
        self._model_override = "opus" if task.get("complexity") == "hard" else None
        revises = sum(r.get("verdict") == "revise" for r in task.get("rounds", []))
        if resume and revises >= 2 and revises % 2 == 0 and task.get("fresh_at") != revises:
            # two rounds without approval: a fresh session with the last RESULT as `prior`, one model tier up
            task["fresh_at"] = revises
            task["fresh_retries"] = int(task.get("fresh_retries", 0)) + 1
            st["sessions"].pop("claude", None)
            self._model_override = "opus"
            prior = json.dumps(task.get("last_result") or {}, ensure_ascii=False)[:2500]
            prompt = ((task.get("prompt") or "") + "\n\n" + prompt + "\n\n"
                      + self._task_block(task, "fix", "Giữ phần đã chạy tốt trong code hiện tại; không lặp cách đã thất bại "
                                                      "(xem risks/blocked_on của prior)", prior))
            resume = False
            self.chat("system", f"🔄 Task {task['id']}: thử lại bằng phiên mới (model mạnh hơn) sau {revises} vòng chưa duyệt, "
                                "giữ nguyên code đã làm.", kind="note", task=task["id"])
        self._stage(task, "dev")
        self.chat("system", f"🛠️ Dev bắt tay vào task {task['id']} (vòng {st['round']}), mọi người chờ chút nhé…")
        label, continued = f"task{task['id']}_r{st['round']}", 0
        while True:
            media_before = self._untracked_media()
            report = self._coding(prompt, label + (f"c{continued}" if continued else ""), resume=resume)
            self_made = self._revert_self_made_assets(media_before)
            self.chat("claude", report["text"] or "(không có tóm tắt)", kind="report", task=task["id"],
                      cost=report.get("cost"), turns=report.get("turns"), tools=report.get("tools"), provider=report.get("provider"))
            if self_made:
                self.chat("system", f"⚠️ Đã hoàn tác {len(self_made)} file asset Dev tự tạo/sửa (chỉ được dùng asset nguyên liệu "
                          "hoặc NodeCanvas qua request_asset): " + ", ".join(self_made[:8]), kind="note", task=task["id"])
                self._add_lessons(task, ["Dev tự tạo/sửa file asset → bị hoàn tác; thiếu asset thì gọi request_asset (NodeCanvas)."])
            self._check_responses(task, "claude")
            res = self.parse_result(report.get("text", ""))
            if res:
                task["last_result"] = res
                self._add_lessons(task, res.get("friction") if isinstance(res.get("friction"), list) else [res.get("friction", "")])
                self._save()
            if self._took_question(task):
                return False
            if self.stop_flag.is_set():
                return False
            self._process_asset_requests()
            self._process_ingredient_requests()
            if not self._continue_without_review(task, res, continued):
                break
            continued += 1
            resume = True
            prompt = ("Tiếp tục ngay milestone kế tiếp của CÙNG task (chưa review): làm hết các milestone/tiêu chí còn lại trong "
                      "lượt này, tự kiểm bằng unity_check sau cụm thay đổi lớn, giữ phần đã làm. Chỉ trả status: done khi toàn bộ "
                      "task xong; blocked khi có blocker thật.\n\nRESULT trước của bạn:\n"
                      + json.dumps(res, ensure_ascii=False)[:1500] + self._inbox())
            self.chat("system", f"⏩ Dev báo còn dở (partial) không có blocker: làm tiếp milestone kế tiếp, chưa review "
                      f"({continued}/{int(st['settings'].get('dev_continue_max', 2))}).", kind="note", task=task["id"])
        self._git("add", "-A")  # stage the dev's work: anything the tester changes outside Tests/ can be undone
        # ---- tester: write tests on the first round, or fix them when the reviewer says they are wrong
        tester_report = None
        if st["settings"].get("tester", True) and (st["round"] == 1 or tester_note or not task.get("has_tests")):
            self._stage(task, "test")
            tester_report = self._tester(task, report["text"], tester_note)
            if self._took_question(task) or self.stop_flag.is_set():
                return False
            self._git("add", "-A")
        diff = self._git("diff", "--cached", "--stat").strip()
        # ---- Unity: compile + run the tester's tests
        self._stage(task, "unity")
        unity = self._unity_check(task)
        smoke = (unity or {}).get("smoke")
        pairs, cov = [], None
        if smoke and smoke.get("entered"):
            from .ingredients import coverage, match_references, merge_seen
            merge_seen(self.dir, smoke.get("seen") or {}, task["id"])
            pairs = match_references(self.ws, self.dir, [self.dir / "shots" / n for n in smoke.get("shots", [])], task["id"])
            cov = coverage(self.ws, self.dir)
            (self.dir / "coverage.json").write_text(json.dumps(cov, ensure_ascii=False), encoding="utf-8")
            smoke["pairs"] = pairs
        fid = None
        if unity and unity.get("ran"):
            from .fidelity import compute
            try:
                fid = compute(self.ws, self.dir, self.project, unity.get("tests"), self.state.get("fidelity_review"))
            except Exception as e:  # measurement must never block the build
                self.chat("system", f"⚠️ Không đo được độ giống: {e}")
        if unity:
            self.chat("system", unity["summary"], kind="compile", ok=unity["ok"], errors=unity.get("errors", [])[:30],
                      tests=unity.get("tests"), mode=unity.get("mode"))
        if smoke:
            self.chat("system", smoke["summary"], kind="smoke", shots=smoke.get("shots", []),
                      errors=smoke.get("errors", [])[:20], entered=smoke.get("entered"), steps=smoke.get("steps", []),
                      scenario=smoke.get("scenario"), pairs=pairs,
                      coverage={k: [v["used"], v["total"]] for k, v in (cov or {}).items() if not k.startswith("_")})
        self.chat("system", f"📊 Những file vừa thay đổi:\n```\n{diff[-3000:] or '(chưa có file nào đổi)'}\n```", kind="diff")
        if self.stop_flag.is_set():
            return False
        # ---- review
        self._stage(task, "review")
        # reference screens of the original that the screenshots should match (closest one per shot, max 3)
        refs, seen_ref = [], set()
        for pr in sorted(pairs, key=lambda x: -x["score"]):
            if pr["ref"] not in seen_ref and len(refs) < 3:
                seen_ref.add(pr["ref"])
                refs.append(self.ws / "videos" / pr["ref_path"])
        tests = (unity or {}).get("tests")
        test_txt = "Không có kết quả test."
        if tests:
            fails = [f"- {t['name']}: {(t.get('error') or '')[:400]}" for t in tests.get("tests", []) if not t.get("ok")]
            test_txt = f"Test: {tests.get('passed', 0)} đạt, {tests.get('failed', 0)} lỗi.\n" + "\n".join(fails[:20])
        review = self._gpt(
            f"{PM_ROLE}\n\nReview task {task['id']}: {task['title']}\nTiêu chí nghiệm thu:\n- " + "\n- ".join(task["acceptance"])
            + f"\n\nBáo cáo của Dev (provider: {report.get('provider', 'theo lượt hiện tại')}):\n{report['text'][:6000]}\n"
            + (f"\nBáo cáo của Tester (provider: {tester_report.get('provider', 'theo lượt hiện tại')}):\n{tester_report['text'][:3000]}\n" if tester_report else "")
            + f"\nThay đổi (git diff --cached --stat):\n{diff[-2500:]}\n\nNội dung diff (đã rút gọn):\n{self._compact_diff()}\n\n"
            + (f"Kết quả Unity: {unity['summary']}\n" + "\n".join(unity.get("errors", [])[:40])
               if unity else "Không chạy Unity (tắt hoặc không có Unity).")
            + f"\n{test_txt}"
            + (f"\n\nChạy thử Play Mode: {smoke['summary']}\n" + "\n".join(
                f"- (x{e['count']}) {e['message'][:500]}" for e in smoke.get("errors", [])[:15])
               + ("\nKịch bản chạy thử (" + str(smoke.get("scenario") or "mặc định") + "):\n" + "\n".join(
                   f"- {'✓' if x.get('ok') else '✗'} {x.get('op')} {x.get('target') or ''}: {x.get('detail') or ''}"
                   for x in smoke.get("steps", [])[:30]) if smoke.get("steps") else "")
               + ("\nẢnh chụp màn hình lúc chạy được đính kèm: kiểm tra màn hình có đúng với task không (trống, hồng, thiếu UI…)."
                  if smoke.get("shots") else "")
               + (f"\n{len(refs)} ảnh cuối trong danh sách đính kèm là màn hình tham chiếu của GAME GỐC. Độ giống đo tự động: "
                  + "; ".join(f"{x['shot']} ↔ {x['ref']} ({x.get('name') or ''}): {x['score']}%" for x in pairs)
                  + ". Giao diện phải giống y chang: nêu cụ thể phần tử lệch (vị trí, cỡ, màu, chữ, asset) trong feedback_for_dev."
                  if refs else "")
               + (f"\nĐộ phủ nguyên liệu (đo lúc chạy, cộng dồn):\n{coverage_text(cov)}" if cov else "")
               + (f"\n{fidelity_text(fid)}" if fid else "")
               + "\nLỗi runtime do code của task này gây ra thì revise; lỗi từ SDK/thư viện stub không liên quan thì chỉ ghi chú."
               if smoke else "")
            + self._sources_review(task, report)
            + "\n\nReview dựa trên diff ở trên (đừng chạy lại `git diff` cho cả project; chỉ mở thêm đúng đoạn file "
              "còn nghi ngờ), so với context_pack.md và brief. verdict=approve nếu đạt tiêu chí, "
              "compile không lỗi và test đạt; revise kèm feedback_for_dev cụ thể; nếu test sai/thiếu (không phải code sai) "
              "đặt tests_need_fix=true và ghi feedback_for_tester; ask_human nếu cần producer quyết định (điền question + "
              "options). Không đòi hoàn hảo: đạt tiêu chí là duyệt. Review TOÀN TASK một lần: nêu TẤT CẢ finding blocking "
              "ngay bây giờ (gom theo milestone), không để dành lỗi cho vòng sau. "
              "\nBắt buộc visual_review=match/different/unverified/not_applicable và visual_differences cụ thể. "
              "Ảnh visual_* có ORIGINAL | CURRENT | ABS DIFF. Chỉ so cùng màn, cùng trạng thái, cùng level; "
              "ảnh fail không chứng minh gameplay khớp. Khác camera, bố cục, prefab, asset, tỷ lệ, lớp hiển thị là blocking "
              "khi task liên quan UI; không phân loại judgement. Điểm similarity nhỏ và best-score lịch sử chỉ là gợi ý, "
              "không chứng minh giống hệt. Thiếu ảnh phù hợp thì unverified, giao Tester scenario chụp ref_XX. "
              "Ngoài verdict, chấm fidelity_score (0–100): game hiện tại giống game gốc bao nhiêu phần, so ảnh chạy thử với "
              "ảnh gốc và với video_analysis.md (luật, nhịp, feel); fidelity_gaps: các điểm còn khác, cụ thể." + self._inbox(),
            REVIEW_SCHEMA, f"task{task['id']}_review{st['round']}",
            images=([self.dir / "shots" / p["visual_audit"]["comparison"] for p in pairs if p.get("visual_audit")][:2]
                    or ([self.dir / "shots" / n for n in (smoke or {}).get("shots", [])][:3] + refs)))
        verdict = review.get("verdict")
        findings = [f for f in review.get("findings") or [] if isinstance(f, dict)]
        visual_findings = self._visual_findings(task, review, pairs) if (self.ws / "ui_reference.json").exists() else []
        findings += visual_findings
        if visual_findings and verdict == "approve":
            verdict = review["verdict"] = "revise"
            review["reasons"] = list(review.get("reasons") or []) + [f["want"] for f in visual_findings]
        blocking = [f for f in findings if f.get("severity") == "blocking"]
        if (review.get("note_to_producer") or "").strip():
            self.chat("gpt", review["note_to_producer"].strip(), kind="note", task=task["id"])
        if verdict == "revise" and findings and not blocking and not (unity and not unity.get("ok")) \
                and not (tests and tests.get("failed")):
            verdict = review["verdict"] = "approve"  # protocol: judgement findings alone never block approval
            self.chat("system", "ℹ️ PM chỉ còn góp ý loại judgement (không bắt buộc): task được duyệt, góp ý chuyển thành bài học.",
                      kind="note", task=task["id"])
            self._add_lessons(task, [f"gợi ý: {f.get('want')} ({f.get('at')})" for f in findings[:4]])
        if blocking:
            self._add_lessons(task, [f"blocking: {f.get('want')} ({f.get('rule')})" for f in blocking[:3]])
        if findings or review.get("preserve") or review.get("validate"):
            fix = ["```", "FIX", f"id:        task{task['id']}/r{st['round']}", "findings:"]
            for f in findings[:12]:
                fix += [f"  - at: {f.get('at')}", f"    severity: {f.get('severity')}", f"    rule: {f.get('rule')}",
                        f"    want: {f.get('want')}"]
            fix += [f"preserve:  {list(review.get('preserve') or [])}", f"validate:  {list(review.get('validate') or ['unity_check'])}",
                    "return:    RESULT", "```"]
            review["feedback_for_dev"] = ((review.get("feedback_for_dev") or "") + "\n\n" + "\n".join(fix)).strip()
        self._process_ingredient_requests()  # the PM may have asked for more evidence while reviewing
        if isinstance(review.get("fidelity_score"), (int, float)):
            st["fidelity_review"] = review["fidelity_score"]
            st["fidelity_gaps"] = list(review.get("fidelity_gaps") or [])[:20]
            try:
                from .fidelity import compute
                fid = compute(self.ws, self.dir, self.project, (unity or {}).get("tests"), review["fidelity_score"])
                self.chat("system", fidelity_text(fid) + ("\n\nCòn khác bản gốc (PM):\n- " + "\n- ".join(st["fidelity_gaps"])
                                                         if st["fidelity_gaps"] else ""), kind="fidelity", score=fid["score"])
            except Exception:
                pass
            self._save()
        review["reasons"] = list(review.get("reasons") or [review.get("summary") or "PM chưa cung cấp lý do cụ thể; cần bổ sung bằng chứng."])
        tests_failed = bool(tests and tests.get("failed"))
        if unity and not unity["ok"] and verdict == "approve":
            verdict = "revise"
            review["summary"] = (review.get("summary", "") + "\nHệ thống chưa cho duyệt vì kiểm tra Unity không đạt.")
            review["feedback_for_dev"] = "Unity báo lỗi compile, sửa hết lỗi:\n" + "\n".join(unity["errors"][:40])
            review["reasons"].append(review["feedback_for_dev"])
            review["next_steps"] = ["Dev sửa lỗi Unity nêu trên, chạy lại compile/test rồi gửi PM review."]
        if tests_failed and verdict == "approve" and not review.get("tests_need_fix"):
            verdict = "revise"
            review["summary"] = (review.get("summary", "") + "\nHệ thống chưa cho duyệt vì còn test lỗi.")
            review["feedback_for_dev"] = (review.get("feedback_for_dev") or "") + "\nCòn test lỗi:\n" + test_txt
            review["reasons"].append("Chưa duyệt vì còn test lỗi:\n" + test_txt)
            review["next_steps"] = ["Dev xử lý nguyên nhân test lỗi, cùng Tester kiểm tra lại và gửi PM review."]
        task.setdefault("rounds", []).append({
            "round": st["round"], "verdict": verdict, "compile_ok": unity["ok"] if unity else None,
            "tests_passed": (tests or {}).get("passed"), "tests_failed": (tests or {}).get("failed"),
            "runtime_errors": len(smoke["errors"]) if smoke and smoke.get("entered") else None})
        if verdict == "revise" and smoke and smoke.get("errors"):
            review["feedback_for_dev"] = (review.get("feedback_for_dev") or "") + "\n\nLỗi runtime khi chạy thử Play Mode:\n" \
                + "\n".join(f"- (x{e['count']}) {e['message'][:600]}" for e in smoke["errors"][:10])
        review["verdict"] = verdict
        review_text = self._review_report(review)
        task["last_review"] = {"round": st["round"], **review, "report": review_text}
        task["rounds"][-1].update(summary=review.get("summary", ""), reasons=review["reasons"],
                                  next_steps=review.get("next_steps") or [])
        pid = uuid.uuid4().hex[:5] if verdict == "revise" else None
        if pid:
            review_text = f"💡 Góp ý #{pid} gửi Dev{' và Tester' if review.get('tests_need_fix') else ''}\n\n" + review_text
            task["last_review"]["report"] = review_text
        self.chat("gpt", review_text, kind="review", verdict=verdict, task=task["id"],
                  reasons=review["reasons"], next_steps=review.get("next_steps") or [],
                  **({"pid": pid, "to": "all" if review.get("tests_need_fix") else "claude"} if pid else {}))
        st["last_tests"] = {"task": task["id"], **(tests or {})} if tests else st.get("last_tests")
        self._save()
        if verdict == "approve":
            if review.get("visual_review") == "match" and not visual_findings:
                task["visual_verified_refs"] = sorted({p["ref"] for p in pairs if p.get("named")})
            return self._accept(task, review.get("summary", ""))
        if verdict == "ask_human":
            self._ask(review.get("question") or "ChatGPT cần bạn quyết định", review.get("options") or [], "gpt",
                      why=review_text, task=task["id"])
            return False
        budget = float(st["settings"].get("task_budget_usd") or 0)
        if budget and task.get("cost", 0) >= budget and not task.get("budget_ok"):
            task["budget_ok"] = True  # ask once per task
            self._save()
            self._ask(f"Task {task['id']} đã dùng khoảng ${task['cost']:.2f} lượt Claude (quy đổi giá API), vượt ngân sách "
                      f"${budget:.0f}/task, mà ChatGPT vẫn yêu cầu sửa. Làm gì tiếp?",
                      ["Cho sửa thêm", "Chấp nhận kết quả hiện tại", "Bỏ qua task này", "Dừng"], "system",
                      why=review_text, task=task["id"], decision_kind="max_rounds")
            return False
        if st["round"] >= int(task.get("recovery_until") or st["settings"].get("max_rounds", 3)):
            if st["settings"].get("auto_collaborate", True):
                return self._coordinate_recovery(task, review)
            self._ask(f"Task {task['id']} đã sửa {st['round']} vòng mà ChatGPT chưa duyệt. Làm gì tiếp?",
                      ["Cho sửa thêm", "Chấp nhận kết quả hiện tại", "Bỏ qua task này", "Dừng"], "system",
                      why=review_text, task=task["id"], decision_kind="max_rounds")
            return False
        if self.stop_flag.is_set():
            return False
        fix_tests = (review.get("feedback_for_tester") or review_text) if review.get("tests_need_fix") else ""
        return self._dev(task, "PM bàn giao để xử lý ngay theo vai trò và skill:\n" + review_text,
                         resume=True, tester_note=fix_tests)

    def _coordinate_recovery(self, task: dict, review: dict) -> bool:
        """Let PM change the technical approach within a bounded, already-authorized task."""
        if self.stop_flag.is_set():
            return False
        cycles = task.get("recovery_cycles", 0)
        limit = max(0, min(5, int(self.state["settings"].get("auto_recovery_cycles", 2))))
        if cycles >= limit:
            task["auto_recovery_exhausted"] = True
            self.state["status"] = "paused"
            self._save()
            self.chat("system", "Đã hết các lượt phối hợp tự khắc phục; task chưa được duyệt. Tạm dừng để tránh lặp vô hạn.\n\n"
                      + self._review_report(review), kind="report", task=task["id"])
            return False
        task["recovery_cycles"] = cycles + 1
        task["recovery_until"] = self.state["round"] + max(1, int(self.state["settings"].get("max_rounds", 3)))
        self._save()
        self.chat("system", f"PM đang phối hợp Dev/Tester đổi phương án kỹ thuật cho task {task['id']} "
                  f"(lượt {cycles + 1}/{limit}); giữ nguyên tiêu chí và ngân sách.", kind="note", task=task["id"])
        plan = self._gpt(
            PM_ROLE + f"\n\nĐiều phối lại task {task['id']}: {task['title']}\nTiêu chí:\n- "
            + "\n- ".join(task["acceptance"]) + "\n\nReview hiện tại:\n" + self._review_report(review)
            + "\n\nCác lượt trước:\n" + json.dumps(task.get("rounds", [])[-5:], ensure_ascii=False)
            + "\nChọn phương án kỹ thuật khác có căn cứ để tránh lặp lỗi. Trong prompt_for_dev nêu: "
              "điều đã thử, nguyên nhân/giả thuyết, lựa chọn và lý do chọn, file/bước cần sửa, phần Dev, phần Tester, "
              "kiểm chứng và dấu hiệu cần dừng. Giữ brief/tiêu chí và quyền từng vai; không yêu cầu producer xử lý lỗi kỹ thuật. "
              "Chỉ gọi ask_human nếu thực sự cần quyền cao hơn theo quy tắc phối hợp.",
            PROMPT_SCHEMA, f"task{task['id']}_coordinate{cycles + 1}")["prompt_for_dev"]
        self.chat("gpt", f"💡 Phương án #{(cpid := uuid.uuid4().hex[:5])} gửi cả đội\n\n" + plan, kind="proposal",
                  task=task["id"], to="all", pid=cpid)
        if self._took_question(task) or self.stop_flag.is_set():
            return False
        return self._dev(task, plan, resume=True,
                         tester_note="Phần dành cho Tester trong phương án PM (chỉ sửa Tests/):\n" + plan
                         if self.state["settings"].get("tester", True) else "")

    def _team_context(self, agent: str) -> str:
        task = self._current()
        if not task:
            return ""
        msgs = self.messages()
        role = {"claude": "claude", "tester": "tester"}.get(agent, "gpt")
        notes = [m for m in msgs if m.get("kind") in ("proposal", "review") and (m.get("data") or {}).get("pid")
                 and m.get("role") != role
                 and (m.get("data") or {}).get("task") == task["id"]
                 and (agent == "gpt" or (m.get("data") or {}).get("to") in (agent, "all"))][-3:]
        answered = {(m.get("data") or {}).get("pid") for m in msgs if m.get("kind") == "response"
                    and m.get("role") == {"claude": "claude", "tester": "tester"}.get(agent, "gpt")}
        out = ""
        pending = [m for m in notes if (m.get("data") or {}).get("pid") not in answered]
        completed = [m for m in notes if (m.get("data") or {}).get("pid") in answered]
        if completed:
            out += "\n\nCác đề xuất bạn đã trả lời; KHÔNG gọi respond_proposal lại: " + ", ".join(
                "#" + (m.get("data") or {})["pid"] for m in completed) + ". Tiếp tục thực hiện và báo kết quả trong RESULT."
        if pending:
            out += ("\n\nĐề xuất gửi bạn (đánh giá theo brief/skill). TRƯỚC KHI LÀM, trả lời từng cái bằng MCP respond_proposal "
                    "(agree / counter / decline + lý do + kế hoạch), rồi mới làm và báo kết quả chi tiết trong RESULT.responses:\n"
                    + "\n".join(f"[#{(m.get('data') or {}).get('pid')} từ {m.get('role')}"
                                 f"{' · bạn đã trả lời' if (m.get('data') or {}).get('pid') in answered else ' · CHƯA trả lời'}] "
                                 f"{m.get('text', '')[:4000]}" for m in pending))
        if agent == "gpt":
            counters = [m for m in msgs if m.get("kind") == "response" and (m.get("data") or {}).get("task") == task["id"]
                        and (m.get("data") or {}).get("decision") in ("counter", "decline")][-4:]
            if counters:
                out += ("\n\nPhản hồi của Dev/Tester với đề xuất (bạn phải chấp nhận hay giữ ý cũ, kèm lý do, trong summary/findings):\n"
                        + "\n".join(f"[{m.get('role')}] {m.get('text', '')[:2500]}" for m in counters))
        return out

    def _check_responses(self, task: dict, agent: str) -> None:
        """Proposals addressed to an agent must be answered (respond_proposal) before it works on them."""
        msgs = self.messages()
        role = {"claude": "claude", "tester": "tester"}.get(agent, "gpt")
        open_ = [(m.get("data") or {}).get("pid") for m in msgs if m.get("kind") in ("proposal", "review")
                 and m.get("role") != role
                 and (m.get("data") or {}).get("pid") and (m.get("data") or {}).get("task") == task["id"]
                 and (m.get("data") or {}).get("to") in (agent, "all")]
        answered = {(m.get("data") or {}).get("pid") for m in msgs if m.get("kind") == "response" and m.get("role") == role}
        missing = [p for p in open_ if p not in answered]
        if missing:
            who = "Dev" if agent == "claude" else "Tester"
            self.chat("system", f"🙏 {who} chưa trả lời đề xuất " + ", ".join(f"#{p}" for p in missing)
                      + " trước khi làm. Lượt sau nhớ trả lời (đồng ý / có cách khác) rồi mới bắt tay vào làm nhé.",
                      kind="note", task=task["id"])
            self._add_lessons(task, [f"{who} bắt tay làm mà chưa trả lời đề xuất {', '.join('#' + p for p in missing)}"])

    @staticmethod
    def _review_report(review: dict) -> str:
        verdict = review.get("verdict")
        title = {"approve": "✅ Duyệt rồi nhé, cảm ơn cả đội!", "revise": "🔁 Gần được rồi, còn vài điểm cần sửa",
                 "ask_human": "🙋 Phần này cần producer quyết định"}.get(verdict, str(verdict))
        reasons = review.get("reasons") or [review.get("summary") or "PM chưa ghi lý do cụ thể."]
        text = (f"**{title}**\n\n📍 **Mình thấy gì:** {review.get('summary') or 'PM chưa mô tả tình hình.'}"
                + "\n\n💬 **" + ("Vì sao duyệt" if verdict == "approve" else "Vì sao chưa duyệt") + "**\n\n"
                + "\n".join(f"- {reason}" for reason in reasons))
        for field, label in (("feedback_for_dev", "🛠️ Gửi Dev"), ("feedback_for_tester", "🧪 Gửi Tester")):
            if review.get(field) and (verdict != "approve" or field == "feedback_for_tester"):
                text += f"\n\n**{label}:**\n\n{review[field]}"
        steps = review.get("next_steps") or []
        if not steps:
            steps = (["Tiếp tục task kế tiếp theo kế hoạch đã duyệt."] if verdict == "approve" else
                     [review.get("question") or "Dev/Tester xử lý các vướng mắc nêu trên, chạy lại kiểm tra và gửi PM review."])
        return text + "\n\n👉 **Tiếp theo**\n\n" + "\n".join(f"- {step}" for step in steps)

    def _compact_diff(self, total: int = 14000, per_file: int = 3500) -> str:
        """Staged diff for the reviewer: code only (no .meta / assets), each file capped, whole thing capped."""
        raw = self._git("diff", "--cached", "--unified=2", "--", "*.cs", "*.json", "*.asmdef")
        out, used = [], 0
        for chunk in re.split(r"(?m)^(?=diff --git )", raw):
            if not chunk.strip():
                continue
            if len(chunk) > per_file:
                chunk = chunk[:per_file] + f"\n… (cắt bớt {len(chunk) - per_file} ký tự của file này)\n"
            if used + len(chunk) > total:
                out.append("… (còn file khác không hiện: xem bằng `git diff --cached -- <file>`)")
                break
            out.append(chunk)
            used += len(chunk)
        return "".join(out) or "(không có thay đổi code)"

    def _process_ingredient_requests(self) -> None:
        """request_ingredient: produce missing evidence (AI research, video re-watch, re-measure…) and share it."""
        f = self.dir / "ingredient_requests.json"
        if not f.exists() or '"queued"' not in f.read_text(encoding="utf-8"):
            return
        from . import research
        self.activity = "Quay lại bước nguyên liệu"
        self.chat("system", "🔁 Đang quay lại bước nguyên liệu để lấy thông tin còn thiếu…", kind="research")
        try:
            handled = research.process(self.ws, self.dir, log=lambda m: None,
                                       max_per_build=int(self.state["settings"].get("research_max", 12)))
        finally:
            self.activity = ""
        if self.project.is_dir():
            self._sync_docs()  # updated rule spec / feel / screens / research answers reach the agents
            rdir = self.project / "Docs" / "ConvertGame" / "research"
            rdir.mkdir(parents=True, exist_ok=True)
            for md in (self.ws / "research").glob("*.md"):
                shutil.copyfile(md, rdir / md.name)
        for r in handled:
            if r["status"] == "done":
                self.chat("system", f"🔁 Đã có thông tin ({r['kind']}): {r.get('question') or ''}\n\n{r.get('summary', '')}"
                                    f"…\n\nĐầy đủ: `Docs/ConvertGame/{r['answer']}`", kind="research")
                self.state.setdefault("inbox", []).append(
                    f"Thông tin bổ sung từ bước nguyên liệu ({r['kind']}) đã có ở Docs/ConvertGame/{r['answer']}: đọc và áp dụng.")
            else:
                self.chat("system", f"🔁 Không lấy được thông tin ({r['kind']}): {r.get('error')}", kind="research")
        self._save()

    def _specialists(self, task: dict) -> str:
        """game-specialists references that match the task, named in the prompt (read only those)."""
        text = f"{task.get('title', '')} {task.get('goal', '')} {' '.join(task.get('acceptance', []))}".lower()
        table = [("unity-ui-specialist", r"\bui\b|popup|màn hình|giao diện|hud|canvas|menu|nút|button|screen"),
                 ("gameplay-programmer", r"luật|rule|core loop|gameplay|thắng|thua|ghép|di chuyển|state"),
                 ("technical-artist", r"vfx|particle|hiệu ứng|shader|material|feel|animation|tween|confetti"),
                 ("sound-designer", r"âm thanh|audio|sound|nhạc|music|rung|haptic|vibrat"),
                 ("level-designer", r"level|màn chơi|độ khó|difficulty|sublevel|tiến trình|progress"),
                 ("economy-designer", r"coin|tiền|giá|price|reward|thưởng|shop|iap|quảng cáo|ads|tim|heart"),
                 ("performance-analyst", r"hiệu năng|performance|fps|bộ nhớ|memory|tối ưu"),
                 ("localization-lead", r"ngôn ngữ|locali|dịch|i2|font|chữ"),
                 ("qa-tester", r"qa|kiểm thử|test|bug|lỗi|hồi quy|regression"),
                 ("release-manager", r"phát hành|release|build|apk|package|store|icon|phiên bản")]
        names = [n for n, pat in table if re.search(pat, text)][:3] or ["unity-specialist"]
        return ("\n\nGóc nhìn chuyên môn cho task này (skill game-specialists): đọc "
                + ", ".join(f"`.claude/skills/game-specialists/references/{n}.md`" for n in names)
                + " (Codex: `.agents/skills/…`) và áp dụng checklist trong đó, theo đúng thứ tự ưu tiên của skill.")

    def retry_failed_assets(self) -> None:
        """Explicitly retry failed requests without re-generating completed assets."""
        if self.thread and self.thread.is_alive():
            raise StudioError("Chờ Studio kết thúc bước hiện tại trước khi thử lại asset.")
        path = self.dir / "asset_requests.json"
        if not path.exists():
            return
        requests = json.loads(path.read_text(encoding="utf-8"))
        count = 0
        for request in requests:
            if request.get("status") != "failed":
                continue
            request.setdefault("failures", []).append({"error": request.get("error", ""), "ts": time.time()})
            request["status"] = "queued"
            request.pop("error", None)
            count += 1
        if count:
            path.write_text(json.dumps(requests, ensure_ascii=False, indent=1), encoding="utf-8")
            self.chat("system", f"Đã xếp lại {count} yêu cầu asset lỗi để tạo từ vùng ảnh gốc bằng NodeCanvas; "
                      "giữ nguyên asset đã tạo thành công và giới hạn quota.", kind="asset")

    def _process_asset_requests(self) -> None:
        """Assets the agents found missing (MCP request_asset): crop the reference screen, NodeCanvas redraws it,
        the result goes to Assets/ConvertGame/Regenerated/. Bounded by settings.nodecanvas_max per build."""
        f = self.dir / "asset_requests.json"
        try:
            reqs = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return
        queued = [r for r in reqs if r.get("status") == "queued"]
        if not queued:
            return
        st = self.state["settings"]
        done = sum(r.get("status") in ("done", "running") for r in reqs)

        def save():
            f.write_text(json.dumps(reqs, ensure_ascii=False, indent=1), encoding="utf-8")

        if not st.get("nodecanvas_auto", True):
            for r in queued:
                r["status"] = "manual"
            save()
            self.chat("system", "🪄 Agent cần asset còn thiếu: " + ", ".join(r["name"] for r in queued)
                      + ". Tự tạo bằng NodeCanvas đang tắt: dùng tab 🪄 Ảnh → Asset.", kind="asset")
            return
        from .nodecanvas import NodeCanvasBridge, regenerate_from_image
        from .nodecanvas import get_bridge
        bridge = get_bridge(callback_url="http://127.0.0.1:7860/nodecanvas/callback")
        if not bridge.signed_in():
            for r in queued:
                r["status"] = "needs_login"
            save()
            self.chat("system", "🪄 Agent cần tạo asset còn thiếu (" + ", ".join(r["name"] for r in queued)
                      + ") nhưng NodeCanvas chưa đăng nhập. Đăng nhập ở tab 🪄 Ảnh → Asset rồi bấm ▶ Tiếp tục.", kind="asset")
            return
        from PIL import Image
        crops = self.dir / "asset_crops"
        crops.mkdir(exist_ok=True)
        dest = self.project / "Assets" / "ConvertGame" / "Regenerated"
        dest.mkdir(parents=True, exist_ok=True)
        for r in queued:
            if self.stop_flag.is_set():
                break
            if done >= int(st.get("nodecanvas_max", 8)):
                r["status"] = "limit"
                self.chat("system", f"🪄 Đã đạt giới hạn {st.get('nodecanvas_max')} asset NodeCanvas cho bản build này; "
                                    f"bỏ qua '{r['name']}'. Tăng giới hạn trong ⚙️ Tuỳ chọn nếu cần.", kind="asset")
                continue
            try:
                img = Image.open(r["source"]).convert("RGB")
                x0, y0, x1, y1 = (float(v) for v in (r.get("box") or [0, 0, 1, 1]))
                pad_x, pad_y = 0.04 * (x1 - x0 or 1), 0.04 * (y1 - y0 or 1)
                box = (max(0, int((x0 - pad_x) * img.width)), max(0, int((y0 - pad_y) * img.height)),
                       min(img.width, int((x1 + pad_x) * img.width)), min(img.height, int((y1 + pad_y) * img.height)))
                crop = crops / f"{r['id']}.png"
                img.crop(box).save(crop)
                r["status"], r["crop"] = "running", str(crop)
                save()
                self.chat("system", f"🪄 Đang tạo asset '{r['name']}' bằng NodeCanvas từ {r.get('ref') or 'ảnh gốc'} "
                                    "(3–6 phút)…", kind="asset", crop=crop.name)
                self.activity = f"NodeCanvas: {r['name']}"
                run = regenerate_from_image(bridge, self.ws, crop, hint=f"{r['name']}: {r.get('description', '')}",
                                            log=lambda *_: None)
                files = []
                for g in run.get("downloaded") or []:
                    src = self.ws / "output" / g["file"]
                    if src.exists():
                        target = dest / f"{re.sub(r'[^A-Za-z0-9_-]+', '_', r['name'])[:40]}_{len(files) + 1}.png"
                        shutil.copyfile(src, target)
                        files.append(target.relative_to(self.project).as_posix())
                r["status"], r["files"] = ("done" if files else "failed"), files
                done += 1
                self.chat("system", (f"🪄 Asset '{r['name']}' đã sẵn sàng: " + ", ".join(files)) if files
                          else f"🪄 NodeCanvas không tạo được asset '{r['name']}' ({run.get('error') or run.get('status')}).",
                          kind="asset")
                if files:
                    self.state.setdefault("inbox", []).append(
                        f"Asset '{r['name']}' (yêu cầu bởi {r.get('agent')}) đã tạo xong: {', '.join(files)}. Dùng nó ở đúng chỗ trên "
                        f"{r.get('ref') or 'màn hình'} như ảnh gốc.")
            except Exception as e:
                r["status"], r["error"] = "failed", str(e)[:300]
                self.chat("system", f"🪄 Lỗi khi tạo asset '{r['name']}': {e}", kind="asset")
            finally:
                self.activity = ""
                save()
        self._save()

    def build_game(self, target: str = "") -> None:
        """Build a playable game (Windows .exe / Android .apk) in a background thread; result in the chat."""
        if self.thread and self.thread.is_alive():
            raise StudioError("Studio đang chạy: tạm dừng trước khi build bản chơi thử")
        if not self.project.is_dir():
            raise StudioError("Project chưa được tạo")
        from .brief import load_brief
        b = load_brief(self.ws)
        target = (target or b.get("release_target") or "windows").lower()

        def work():
            res = unity_run.build_player(self.project, self.dir / "out", target, exe=self._unity_editor(),
                                         name=b.get("release_name") or "", package=b.get("release_package") or "",
                                         version=b.get("release_version") or "", holder=self,
                                         say=lambda m: self.chat("system", m))
            self.state["last_build"] = {**res, "ts": time.time(), "target": target}
            self._save()
            if res.get("ok"):
                self.chat("system", f"📦 Đã build bản chơi thử {target}: `{res.get('path')}` ({res.get('size_mb')} MB, "
                                    f"{res.get('seconds')} s; {res.get('product')} · {res.get('id')} · v{res.get('version')}).",
                          kind="build", ok=True, path=res.get("path"))
            else:
                self.chat("system", f"❌ Build {target} lỗi:\n- " + "\n- ".join(res.get("errors", [])[:12]), kind="build", ok=False)
            self.activity = ""

        self.activity = f"Unity: build {target}"
        self.thread = threading.Thread(target=work, daemon=True)
        self.thread.start()

    def _took_question(self, task: dict) -> bool:
        """An agent called ask_human: turn it into the pending decision and stop the loop."""
        f = self.dir / "pending_question.json"
        if not f.exists():
            return False
        q = json.loads(f.read_text(encoding="utf-8"))
        f.unlink(missing_ok=True)
        with self.lock:
            self.state["pending"] = {**q, "task": task["id"]}
            self.state["status"] = "waiting_human"
            self._save()
        return True

    def _tester(self, task: dict, dev_report: str, fix_note: str = "") -> dict:
        self.chat("system", f"🧪 Tester đang viết test và kịch bản chạy thử cho task {task['id']}…")
        self._ensure_harness()
        if fix_note:
            prompt = f"ChatGPT (reviewer) nhận xét test chưa đúng, sửa lại test (không nới lỏng tiêu chí):\n{fix_note}"
            resume = bool(self.state["sessions"].get("tester"))
            if not resume:
                prompt = TESTER_RULES + "\n\n" + prompt
        else:
            prompt = (f"{TESTER_RULES}\n\nTask {task['id']}: {task['title']}\nMục tiêu: {task['goal']}\nTiêu chí nghiệm thu:\n- "
                      + "\n- ".join(task["acceptance"]) + f"\n\nChỉ dẫn PM đã giao cho dev:\n{(task.get('prompt') or '')[:5000]}"
                      f"\n\nBáo cáo của dev:\n{dev_report[:4000]}\n\nViết test vào {TEST_DIR}/Task{task['id']}Tests.cs.")
            resume = False
        try:
            rep = self._coding(prompt, f"task{task['id']}_tester_r{self.state['round']}", resume=resume, agent="tester")
        except SandboxSetupError:
            self._keep_only_tests()
            raise
        reverted = self._keep_only_tests()
        self._check_responses(task, "tester")
        task["has_tests"] = (self.project / TEST_DIR / f"Task{task['id']}Tests.cs").exists() or task.get("has_tests", False)
        self._save()
        self.chat("tester", (rep["text"] or "(không có tóm tắt)")
                  + (f"\n\n⚠️ Đã hoàn tác {len(reverted)} file Tester sửa ngoài thư mục Tests: " + ", ".join(reverted[:8])
                     if reverted else ""), kind="tests", task=task["id"], cost=rep.get("cost"), turns=rep.get("turns"),
                  tools=rep.get("tools"), provider=rep.get("provider"))
        return rep

    def _continue_without_review(self, task: dict, res: dict | None, continued: int) -> bool:
        """Large tasks: a Dev turn that ends `partial` with no blocker goes on with the next milestone instead of
        paying a Tester + Unity + PM review round for half-done work. Bounded by settings and the task budget."""
        settings = self.state["settings"]
        if not settings.get("large_tasks", True) or continued >= int(settings.get("dev_continue_max", 2)):
            return False
        if not res or str(res.get("status", "")).strip().lower() != "partial":
            return False
        blocked = res.get("blocked_on")
        if isinstance(blocked, list):
            blocked = [b for b in blocked if str(b).strip().lower() not in ("", "none", "-", "không", "null")]
        elif str(blocked or "").strip().lower() in ("", "none", "-", "không", "null", "[]"):
            blocked = None
        if blocked:
            return False
        budget = float(settings.get("task_budget_usd") or 0)
        return not (budget and float(task.get("cost") or 0) >= budget)

    def _untracked_media(self) -> set[str]:
        out = self._git("-c", "core.quotepath=false", "ls-files", "--others", "--exclude-standard")
        return {x.strip() for x in out.splitlines() if x.strip() and _is_media(x)}

    def _revert_self_made_assets(self, before: set[str]) -> list[str]:
        """ASSET_RULES: undo media files an agent created or edited itself. Extracted originals are tracked since the
        baseline commit and NodeCanvas output is added by the studio between turns, so neither is touched here."""
        new = sorted(self._untracked_media() - before)
        changed = [x.strip() for x in self._git("-c", "core.quotepath=false", "diff", "--name-only").splitlines()
                   if x.strip() and _is_media(x)]
        for f in new:  # the file and the .meta Unity generated for it
            (self.project / f).unlink(missing_ok=True)
            (self.project / (f + ".meta")).unlink(missing_ok=True)
        for f in changed:
            self._git("checkout", "--", f)
        return new + changed

    def _keep_only_tests(self) -> list[str]:
        """Undo every change the tester made outside the Tests folder (dev work is staged, tester work is not)."""
        changed = [x for x in self._git("diff", "--name-only").splitlines() if x.strip()]
        new = [x for x in self._git("ls-files", "--others", "--exclude-standard").splitlines() if x.strip()]
        bad = [x for x in changed + new if not x.replace("\\", "/").startswith(TEST_DIR + "/")]
        for f in bad:
            if f in new:
                (self.project / f).unlink(missing_ok=True)
            else:
                self._git("checkout", "--", f)
        return bad

    def _accept(self, task: dict, note: str) -> bool:
        self._git("add", "-A")
        self._git("commit", "-q", "-m", f"task {task['id']}: {task['title']}")
        sha = self._git("rev-parse", "--short", "HEAD").strip()
        task["status"] = "done"
        task["stage"] = "done"
        task["commit"] = sha
        self._save()
        self.chat("system", f"🎉 Xong task {task['id']} rồi! Đã lưu lại (commit {sha}).", kind="task_done", task=task["id"])
        return True

    # ---------- agents
    def _mcp_env(self, agent: str) -> dict:
        return {"CONVERTGAME_STUDIO_DIR": str(self.dir), "CONVERTGAME_AGENT": agent, "PYTHONPATH": str(ROOT),
                "CONVERTGAME_PROJECT_DIR": str(self.project),
                "PYTHONIOENCODING": "utf-8"}

    def _run_proc(self, cmd: list[str], log_name: str, cwd: Path, stdin: str | None = None) -> tuple[int, str]:
        timeout = int(self.state["settings"].get("agent_timeout_min", 40)) * 60
        log = self.dir / "logs" / f"{time.strftime('%m%d-%H%M%S')}_{log_name}.jsonl"
        with log.open("w", encoding="utf-8") as out:
            self.proc = subprocess.Popen(cmd, cwd=cwd, stdout=out, stderr=subprocess.STDOUT,
                                         stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                                         env={**os.environ, "PYTHONIOENCODING": "utf-8",
                                              "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
                                              "MCP_TOOL_TIMEOUT": "1500000", "MCP_TIMEOUT": "60000"})
            if stdin is not None:
                self.proc.stdin.write(stdin.encode("utf-8"))
                self.proc.stdin.close()
            who = ("ChatGPT" if log_name.startswith("gpt") else
                   "Claude PM" if log_name.startswith("claude_pm_") else
                   "Codex Tester" if log_name.startswith("codex_tester_") else
                   "Codex Dev" if log_name.startswith("codex_") else
                   "Tester" if "_tester_" in log_name else "Claude Dev")
            t0, pos = time.time(), 0
            code = None
            while code is None:
                try:
                    code = self.proc.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    if time.time() - t0 > timeout:
                        self.proc.kill()
                        code = -9
                out.flush()
                try:  # live "what is the agent doing" line for the UI
                    with log.open(encoding="utf-8", errors="replace") as fh:
                        fh.seek(pos)
                        chunk = fh.read()
                        pos = fh.tell()
                    act = _activity(chunk)
                    if act:
                        self.activity = f"{who}: {act}"
                except OSError:
                    pass
        self.proc = None
        self.activity = ""
        return code, log.read_text(encoding="utf-8", errors="replace")

    def _gpt(self, prompt: str, schema: dict, label: str, images: list[Path] | None = None) -> dict:
        """PM/reviewer and Prompt Writer: prefer Codex; Claude (read-only) takes over while Codex is out of quota."""
        writer = label.startswith("promptwriter_")
        prompt += "" if writer else self._team_context("gpt")
        answers = self.state.get("answers", [])[-15:]
        if answers and "Quyết định trước đó" not in prompt:
            prompt += "\n\nCác quyết định của producer đến nay (phải tuân theo):\n" + "\n".join(
                f"- {a.get('question', '')[:200]} → {a.get('answer')}" for a in answers)
        routing = self.state.setdefault("pm_routing", {})
        role = "Prompt Writer" if writer else "PM/reviewer"
        if time.time() >= routing.get("codex_retry_at", 0):
            try:
                result = self._codex_pm(prompt, schema, label, images)
            except QuotaError as exc:
                routing["codex_retry_at"] = time.time() + 15 * 60
                routing["codex_unavailable_reason"] = str(exc)
                self._save()
                self.chat("system", f"{exc}\nChuyển sang Claude {role} (chỉ đọc); thử lại Codex sau 15 phút.", kind="quota")
            else:
                if routing.get("codex_retry_at"):
                    self.chat("system", "Codex đã dùng được; PM/reviewer quay lại Codex.")
                routing.pop("codex_retry_at", None)
                routing.pop("codex_unavailable_reason", None)
                routing["pm"] = "codex"
                self._save()
                return result
        if self.stop_flag.is_set():
            raise StudioError("Đã dừng trước khi chuyển PM sang Claude.")
        if routing.get("pm") != "claude":
            self.chat("system", f"Claude {role} tiếp nhận vì Codex đang tạm hết lượt: "
                      + routing.get("codex_unavailable_reason", "đang chờ thử lại sau lỗi quota"))
        routing["pm"] = "claude"
        self._save()
        return self._claude_pm(prompt, schema, label, images)

    def _claude_pm(self, prompt: str, schema: dict, label: str, images: list[Path] | None = None) -> dict:
        """Claude as read-only PM/reviewer or Prompt Writer: no Write/Edit/shell, JSON answer for the given schema."""
        writer = label.startswith("promptwriter_")
        agent = "promptwriter" if writer else "gpt"  # MCP role stays PM (read-only tools), never the Dev slot
        exe = find_claude()
        if not exe:
            raise QuotaError("Codex hết lượt dùng và không tìm thấy Claude Code CLI để thay PM.")
        mcp_cfg = self.dir / f"mcp_claude_pm_{agent}.json"
        servers = {} if writer else {"convertgame": {"command": sys.executable, "args": ["-m", "convertgame.studio_mcp"],
                                                     "env": self._mcp_env(agent)}}
        mcp_cfg.write_text(json.dumps({"mcpServers": servers}), encoding="utf-8")
        tools = "Read,Glob,Grep,Skill"
        cmd = [str(exe), "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "default",
               "--tools", tools, "--allowedTools", tools + ("" if writer else ",mcp__convertgame"),
               "--disallowedTools", "Write,Edit,NotebookEdit,Bash",
               "--mcp-config", str(mcp_cfg), "--strict-mcp-config", "--setting-sources", "project"]
        model = self.state["settings"].get("pm_claude_model") or self.state["settings"].get("claude_model")
        if model:
            cmd += ["--model", model]
        # one session per PM scope (plan / task), never shared with the Dev or Tester sessions
        key = "claude_pm"
        scope = label if writer else ("plan" if schema is PLAN_SCHEMA else label.split("_")[0])
        if not writer and self.state["sessions"].get(key + "_scope") != scope:
            self.state["sessions"].pop(key, None)
            self.state["sessions"][key + "_scope"] = scope
        sid = None if writer else self.state["sessions"].get(key)
        if sid:
            cmd += ["--resume", sid]
        pics = [str(f) for f in (images or []) if Path(f).is_file()]
        header = ("STUDIO ROLE: " + ("PROMPT WRITER" if writer else "PM/REVIEWER")
                  + " (Claude thay Codex vì Codex hết quota). Vai chỉ đọc: KHÔNG sửa/tạo file, không chạy lệnh. "
                  "Mọi chỗ gọi 'ChatGPT'/'Codex PM' bên dưới là bạn ở vai này. Dùng tool Skill đọc `studio-task-workflow` "
                  "(hàng PM/reviewer) và skill phù hợp (faithful-clone, unity-visual-reconstruction…) trước khi kết luận.\n"
                  + PROVIDER_FALLBACK_RULE + "\n" + ASSET_RULES
                  + ("\nẢnh đính kèm (mở bằng Read): " + ", ".join(pics) + "\n" if pics else "")
                  + "\nKẾT QUẢ: trả lời cuối cùng là DUY NHẤT một object JSON hợp lệ (có thể đặt trong ```json```) đúng schema:\n"
                  + json.dumps(schema, ensure_ascii=False) + "\n\n")
        code, out = self._run_proc(cmd, f"claude_pm_{label}", self.project, stdin=header + prompt)
        text, cost, quota, is_error = "", 0.0, "", False
        for line in out.splitlines():
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            if (d.get("api_error_status") == 429 or d.get("error") == "rate_limit"
                    or d.get("api_error") in {"usage_limit_reached", "rate_limit_error"}):
                quota = d.get("result") or "Claude rate limit"
            if d.get("session_id") and not writer:
                self.state["sessions"][key] = d["session_id"]
            if d.get("type") == "result":
                is_error = bool(d.get("is_error"))
                text, cost = d.get("result") or "", d.get("total_cost_usd") or 0.0
                if isinstance(d.get("structured_output"), dict):
                    text = json.dumps(d["structured_output"], ensure_ascii=False)
        usage = self.state.setdefault("usage", {}).setdefault("claude_pm", {"runs": 0, "cost": 0.0})
        usage["runs"] += 1
        usage["cost"] = round(usage.get("cost", 0.0) + float(cost or 0), 4)
        self._save()
        err = text or _agent_error(out)
        if quota or ((is_error or code != 0 or len(text) < 300) and LIMIT_RE.search(err) and not _json_object(text)):
            raise QuotaError(f"Codex và Claude đều đang hết lượt dùng (PM): {quota or err}")
        result = _json_object(text)
        if result is None:
            if sid and (is_error or code != 0):  # stale session: start a fresh one once
                self.state["sessions"].pop(key, None)
                self._save()
                return self._claude_pm(prompt, schema, label + "_retry", images)
            raise StudioError(f"Claude PM không trả JSON hợp lệ (exit {code}): {err[:500]}")
        required = schema.get("required", [])
        if required and not any(k in result for k in required):
            raise StudioError(f"Claude PM trả JSON không theo schema (thiếu {', '.join(required)})")
        empty = {"string": "", "array": [], "boolean": False, "number": 0, "integer": 0, "object": {}}
        for k in required:  # Codex enforces strict schemas; fill optional-in-practice fields Claude omitted
            if k not in result:
                kind = (schema.get("properties", {}).get(k) or {}).get("type")
                result[k] = json.loads(json.dumps(empty.get(kind if isinstance(kind, str) else "string", "")))
        return result

    def _codex_pm(self, prompt: str, schema: dict, label: str, images: list[Path] | None = None) -> dict:
        writer = label.startswith("promptwriter_")
        agent = "promptwriter" if writer else "gpt"
        exe = find_codex()
        if not exe:
            raise StudioError("Không tìm thấy Codex CLI (ChatGPT). Cài Codex và chạy `codex login`.")
        tmp = Path(tempfile.mkdtemp(prefix="cg_gpt_", dir=self.dir / "logs"))
        (tmp / "schema.json").write_text(json.dumps(schema), encoding="utf-8")
        env = self._mcp_env(agent)
        cfg = ["-c", 'sandbox_mode="read-only"',  # reviewer never writes, also when a thread is resumed
               "-c", f"mcp_servers.convertgame.command={json.dumps(sys.executable)}",
               "-c", 'mcp_servers.convertgame.args=["-m", "convertgame.studio_mcp"]',
               "-c", 'mcp_servers.convertgame.default_tools_approval_mode="approve"',  # our own read-only tools
               "-c", "mcp_servers.convertgame.env={" + ", ".join(f"{k} = {json.dumps(v)}" for k, v in env.items()) + "}"]
        if writer:
            cfg = ["-c", 'sandbox_mode="read-only"', "-c", 'approval_policy="never"',
                   "-c", 'mcp_servers.convertgame.enabled=false']
        model = ["-m", self.state["settings"]["gpt_model"]] if self.state["settings"].get("gpt_model") else []
        effort = self.state["settings"].get("gpt_effort")
        if effort:
            cfg += ["-c", f'model_reasoning_effort="{effort}"']
        # one thread per task (instruction + its reviews). A thread that lives across tasks resends everything it
        # ever read on every call: measured 200 k → 1.1 M input tokens per call after one task.
        scope = label if writer else ("plan" if schema is PLAN_SCHEMA else label.split("_")[0])
        if self.state["sessions"].get(agent + "_scope") != scope:
            self.state["sessions"].pop(agent, None)
            self.state["sessions"][agent + "_scope"] = scope
        thread = None if writer else self.state["sessions"].get(agent)
        base = [str(exe), "exec"] + (["resume", thread] if thread else [])
        cmd = base + ["--json", "--skip-git-repo-check", *cfg, *model, "--output-schema", str(tmp / "schema.json"),
                      "-o", str(tmp / "last.json")]
        if not thread:
            cmd += ["-C", str(self.project)]
        cmd += [f"--image={f}" for f in (images or []) if Path(f).is_file()]
        cmd.append("-")  # prompt from stdin (no Windows command-line length limit)
        code, out = self._run_proc(cmd, f"gpt_{label}", self.project, stdin=prompt)
        usage = self.state.setdefault("usage", {}).setdefault(agent, {"runs": 0, "tokens": 0})
        usage["runs"] += 1
        spent = 0
        for m_ in re.finditer(r'"type":"turn\.completed".*?"input_tokens":(\d+).*?"output_tokens":(\d+)', out):
            spent = int(m_.group(1)) + int(m_.group(2))  # the CLI reports the thread's running total
        prev = self.state["sessions"].get(agent + "_total", 0) if thread else 0
        delta = max(0, spent - prev)
        self.state["sessions"][agent + "_total"] = spent
        usage["tokens"] = usage.get("tokens", 0) + delta
        usage["last"] = delta
        m = re.search(r'"thread_id"\s*:\s*"([0-9a-f-]{36})"', out)
        if m:
            self.state["sessions"][agent] = m.group(1)
            self._save()
        try:
            text = (tmp / "last.json").read_text(encoding="utf-8")
            return json.loads(text[text.find("{"):text.rfind("}") + 1])
        except (OSError, ValueError):
            err = _agent_error(out)
            if LIMIT_RE.search(err):
                raise QuotaError(f"ChatGPT đã hết lượt dùng của gói: {err}")
            if thread and code != 0:  # stale thread: start a fresh one once
                self.state["sessions"].pop(agent, None)
                self._save()
                return self._codex_pm(prompt, schema, label + "_retry", images)
            raise StudioError(f"ChatGPT không trả kết quả (exit {code}): {err}")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)

    def _coding(self, prompt: str, label: str, resume: bool = False, agent: str = "claude") -> dict:
        """Prefer Claude; periodically retry it while Codex handles quota downtime."""
        if self.project.is_dir():
            self.state["skills"] = self._install_skills()
        self._sync_agent_rules()
        prompt += self._team_context(agent)
        prompt += ("\n\n(Nhắc giao tiếp, xem mục 'Giao tiếp thân thiện' trong CLAUDE.md/AGENTS.md: dòng đầu **in đậm** có 1 emoji "
                   "nói điều đã xảy ra; 1–2 câu tóm tắt cho người chơi; các mục **Đã làm**, **Kết quả kiểm tra**, **Tiếp theo** "
                   "với gạch đầu dòng ngắn; trả lời đề xuất bằng respond_proposal trước khi làm; kết thúc bằng đúng một khối ```RESULT```. "
                   "Bám sát nguyên liệu: đọc từng nguồn trong `sources:` của TASK (Docs/ConvertGame/sources.md), chép giá trị kèm nguồn, "
                   "ghi `sources_used` trong RESULT, không tự tính/ước lượng; thiếu thì request_ingredient.)")
        routing = self.state.setdefault("coding_routing", {})
        tried_claude = time.time() >= routing.get("claude_retry_at", 0)
        if tried_claude:
            try:
                switched = routing.get(agent) == "codex"
                handoff = self._recap(agent) + "\n\n" if switched else ""
                result = self._claude(handoff + prompt, label, resume=resume and not switched, agent=agent)
            except (QuotaError, ClaudeUnavailableError) as exc:
                routing["claude_retry_at"] = time.time() + 15 * 60
                routing["claude_unavailable_reason"] = str(exc)
                self._save()
                role = "Tester" if agent == "tester" else "Dev"
                self.chat("system", f"{exc}\nChuyển sang Codex {role}; thử lại Claude sau 15 phút ở lượt phù hợp.", kind="quota")
            else:
                if routing.get("claude_retry_at"):
                    self.chat("system", "Claude đã dùng được; quay lại Claude Code.")
                routing.pop("claude_retry_at", None)
                routing.pop("claude_unavailable_reason", None)
                routing[agent] = "claude"
                self._save()
                result.setdefault("provider", "claude")
                return result
        if self.stop_flag.is_set():
            raise StudioError("Đã dừng trước khi chuyển agent.")
        routing[agent] = "codex"
        self._save()
        role = "Tester" if agent == "tester" else "Dev"
        self.chat("system", f"Codex {role} tiếp nhận task vì Claude đang tạm không khả dụng: "
                  + routing.get("claude_unavailable_reason", "đang chờ thử lại sau lỗi quota"))
        try:
            result = self._codex_coding(self._recap(agent) + "\n\n" + prompt, label, agent)
        except QuotaError as exc:
            if tried_claude:  # both providers are out: pause with a report
                raise
            # Claude was only cooling down: try it right away instead of pausing (same role, fresh session + recap)
            self.chat("system", f"{exc}\nCodex {role} hết lượt; thử lại Claude {role} ngay.", kind="quota")
            result = self._claude(self._recap(agent) + "\n\n" + prompt, label, resume=False, agent=agent)
            routing.pop("claude_retry_at", None)
            routing.pop("claude_unavailable_reason", None)
            routing[agent] = "claude"
            self._save()
            result.setdefault("provider", "claude")
            return result
        result.setdefault("provider", "codex")
        return result

    def _codex_coding(self, prompt: str, label: str, agent: str) -> dict:
        exe = find_codex()
        if not exe:
            raise StudioError("Không tìm thấy Codex CLI để thay Claude. Cài Codex và chạy `codex login`.")
        env = self._mcp_env(agent)
        cfg = ["-c", 'sandbox_mode="workspace-write"', "-c", 'approval_policy="never"',
               "-c", f"mcp_servers.convertgame.command={json.dumps(sys.executable)}",
               "-c", 'mcp_servers.convertgame.args=["-m", "convertgame.studio_mcp"]',
               "-c", 'mcp_servers.convertgame.default_tools_approval_mode="approve"',
               "-c", "mcp_servers.convertgame.env={" + ", ".join(f"{k} = {json.dumps(v)}" for k, v in env.items()) + "}"]
        model = self.state["settings"].get("gpt_model")
        with tempfile.TemporaryDirectory(prefix="cg_coder_", dir=self.dir / "logs") as tmp:
            output = Path(tmp) / "last.txt"
            cmd = [str(exe), "exec", "--json", "--skip-git-repo-check", *cfg,
                   *(["-m", model] if model else []), "-C", str(self.project), "-o", str(output), "-"]
            instructions = ("STUDIO ROLE: " + ("TESTER. Only edit Assets/Editor/ConvertGameStudio/Tests/.\n" + TESTER_RULES
                            if agent == "tester" else
                            "DEV. You are authorized to implement and edit game code in this project as Claude's replacement. "
                            "You are NOT the PM/reviewer. Instructions naming Claude as implementer now refer to you. "
                            "Do not ask for permission merely to implement the assigned task.\n" + DEV_RULES)
                            + "\n" + AGENT_ROLES + "\n" + REPORT_RULES + "\n" + COLLAB_RULES + "\n" + TESTER_FALLBACK_RULE
                            + "\n" + PROVIDER_FALLBACK_RULE + "\n" + LARGE_TASK_RULES + "\n" + ASSET_RULES
                            + "\nRead CLAUDE.md and AGENTS.md if present. Read .agents/skills/studio-task-workflow/SKILL.md first. "
                            "List .agents/skills/ (or .claude/skills/) and read relevant SKILL.md "
                            "and required references BEFORE editing. Follow the skills and producer brief. "
                            "Continue implementing the current task, preserving existing edits. "
                            "Use convertgame MCP tools for context, checks and producer decisions. "
                            "Report skills used, code changes and validation results.\n\n")
            code, out = self._run_proc(cmd, f"codex_{agent}_{label}", self.project, stdin=instructions + prompt)
            if _sandbox_setup_failed(out):
                raise SandboxSetupError(
                    f"Codex {agent}: Windows sandbox helper_unknown_error: setup refresh had errors. "
                    "Kiểm tra log CODEX_HOME/.sandbox và owner/ACL của .agents trong project. "
                    "Giữ nguyên sandbox; cần xác minh đọc skill/harness và ghi Tests trước khi thử lại task.")
            text = output.read_text(encoding="utf-8") if output.exists() else ""
            if code != 0 or not text.strip():
                err = _agent_error(out)
                if LIMIT_RE.search(err):
                    raise QuotaError(f"Codex cũng hết lượt dùng: {err}")
                raise StudioError(f"Codex code lỗi (exit {code}): {err}")
        usage = self.state.setdefault("usage", {}).setdefault("codex_coding", {"runs": 0})
        usage["runs"] += 1
        self.chat("system", f"Codex đã hoàn thành bước {label} ({agent}).")
        return {"text": text, "cost": 0, "turns": None, "tools": None, "provider": "codex"}

    def _claude(self, prompt: str, label: str, resume: bool = False, agent: str = "claude") -> dict:
        exe = find_claude()
        if not exe:
            raise StudioError("Không tìm thấy Claude Code CLI")
        mcp_cfg = self.dir / f"mcp_{agent}.json"
        mcp_cfg.write_text(json.dumps({"mcpServers": {"convertgame": {
            "command": sys.executable, "args": ["-m", "convertgame.studio_mcp"], "env": self._mcp_env(agent)}}}),
            encoding="utf-8")
        cmd = [str(exe), "-p", "--output-format", "stream-json", "--verbose", "--permission-mode", "acceptEdits",
               "--tools", "Read,Write,Edit,Glob,Grep,TodoWrite,Skill",  # no shell, no web, no sub-agents
               "--allowedTools", "Read,Write,Edit,Glob,Grep,TodoWrite,Skill,mcp__convertgame",
               "--mcp-config", str(mcp_cfg), "--strict-mcp-config",  # only our MCP, not the user's connectors
               "--setting-sources", "project"]  # no user-level plugins / skills: ~6 k tokens less on every turn
        model = self.state["settings"].get("tester_model" if agent == "tester" else "claude_model")
        if agent == "claude" and getattr(self, "_model_override", None):
            model = self._model_override
        if model:
            cmd += ["--model", model]
        sid = self.state["sessions"].get(agent)
        if resume and sid and self.state["sessions"].get(agent + "_ctx", 0) > 70_000:
            # the session got big: every further turn would resend it. Start clean with a short recap instead.
            resume = False
            prompt = ("(Phiên trước của bạn cho task này đã được đóng để tiết kiệm context. Code bạn sửa vẫn nằm trong project; "
                      "xem nhanh bằng Grep/Read đúng file cần.)\n\n" + self._recap(agent) + "\n\n" + prompt)
        if resume and sid:
            cmd += ["--resume", sid]
        prompt = ("Đọc skill studio-task-workflow và skill phù hợp trước khi thực hiện. Vai trò lượt này: "
                  + ("Tester: chỉ sửa Tests/." if agent == "tester" else "Dev: triển khai code theo task PM.")
                  + " Asset: chỉ dùng asset nguyên liệu hoặc NodeCanvas (request_asset), không tự tạo/tự dựng asset"
                    " (mục 'Nguồn asset' trong CLAUDE.md)."
                  + ("" if agent == "tester" else " Làm trọn task lớn (mọi milestone) trong lượt này; status done chỉ khi xong toàn task.")
                  + "\n\n" + REPORT_RULES + "\n" + COLLAB_RULES + "\n\n" + prompt)
        code, out = self._run_proc(cmd, f"claude_{label}", self.project, stdin=prompt)
        text, cost, turns, tools = "", None, None, 0
        ctx = tokens = 0
        result_error = False
        quota_error = ""
        startup_failure = ""
        for line in out.splitlines():
            if not line.startswith("{"):
                continue
            try:
                d = json.loads(line)
            except ValueError:
                continue
            # Claude can exit 0 with subtype=success even for a rejected quota request.
            # Prefer its structured error fields over human-readable wording.
            if (d.get("api_error_status") == 429 or d.get("error") == "rate_limit"
                    or d.get("api_error") in {"usage_limit_reached", "rate_limit_error"}):
                content = d.get("message", {}).get("content", []) if isinstance(d.get("message"), dict) else []
                quota_error = (d.get("result") or " ".join(c.get("text", "") for c in content
                                                           if isinstance(c, dict)) or "Claude rate limit")
            if d.get("session_id"):
                self.state["sessions"][agent] = d["session_id"]
            if d.get("type") == "assistant":
                tools += sum(1 for c in d.get("message", {}).get("content", []) if c.get("type") == "tool_use")
                u = d.get("message", {}).get("usage") or {}
                ctx = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + u.get("cache_creation_input_tokens", 0)
                tokens += ctx + u.get("output_tokens", 0)
            if d.get("type") == "result":
                result_error = bool(d.get("is_error"))
                startup_failure = d.get("startup_failure_reason") or ""
                text, cost, turns = d.get("result") or "", d.get("total_cost_usd"), d.get("num_turns")
                if d.get("is_error") and not text:
                    text = "; ".join(str(e) for e in (d.get("errors") or [])) or f"(lỗi: {d.get('subtype')})"
        self._save()
        if quota_error:
            raise QuotaError(f"Claude đã hết lượt dùng của gói: {quota_error}")
        if (result_error or code != 0 or len(text) < 300) and LIMIT_RE.search(text or _agent_error(out)):
            raise QuotaError(f"Claude đã hết lượt dùng của gói: {text or _agent_error(out)}")
        if result_error or code != 0:
            err = text or _agent_error(out)
            if LIMIT_RE.search(err):
                raise QuotaError(f"Claude đã hết lượt dùng của gói: {err}")
            missing_session = "no conversation found with session id" in err.lower()
            if missing_session:
                for key in (agent, agent + "_ctx", agent + "_cost"):
                    self.state["sessions"].pop(key, None)
                self._save()
            if missing_session or startup_failure == "org_config_required_unavailable":
                raise ClaudeUnavailableError(f"Claude không khởi động được (exit {code}): {err}")
            raise StudioError(f"Claude Code lỗi (exit {code}): {err}")
        # total_cost_usd is the session's running total when a session is resumed: charge only the increase
        prev_cost = self.state["sessions"].get(agent + "_cost", 0.0) if (resume and sid) else 0.0
        spent = max(0.0, (cost or 0) - prev_cost)
        self.state["sessions"][agent + "_cost"] = cost or 0
        self.state["sessions"][agent + "_ctx"] = ctx  # context size of the last turn
        usage = self.state.setdefault("usage", {}).setdefault(agent, {"runs": 0, "cost": 0.0})
        usage["runs"] += 1
        usage["cost"] = round(usage["cost"] + spent, 4)
        usage["tokens"] = usage.get("tokens", 0) + tokens
        usage["last_ctx"] = ctx
        cur = self._current()
        if cur is not None:
            cur["cost"] = round(cur.get("cost", 0) + spent, 4)
        self._save()
        return {"text": text, "cost": spent, "turns": turns, "tools": tools, "ctx": ctx}

    def _recap(self, agent: str) -> str:
        task = self._current() or {}
        files = self._git("diff", "--cached", "--stat").strip()[-1500:]
        base = (f"Task {task.get('id')}: {task.get('title')}\nTiêu chí nghiệm thu:\n- " + "\n- ".join(task.get("acceptance", []))
                + f"\n\nFile đã thay đổi tới giờ (git diff --cached --stat):\n{files or '(chưa có)'}")
        if agent == "tester":
            return TESTER_RULES + "\n\n" + base
        return base + f"\n\nChỉ dẫn gốc của PM (rút gọn):\n{(task.get('prompt') or '')[:3500]}"

    # ---------- Unity compile check
    def _unity_editor(self) -> Path | None:
        try:
            ver = re.search(r"m_EditorVersion: (\S+)", (self.project / "ProjectSettings/ProjectVersion.txt")
                            .read_text(encoding="utf-8")).group(1)
        except (OSError, AttributeError):
            src = self.ws / "unity_project/ExportedProject/ProjectSettings/ProjectVersion.txt"
            try:
                ver = re.search(r"m_EditorVersion: (\S+)", src.read_text(encoding="utf-8")).group(1)
            except (OSError, AttributeError):
                return None
        from .unity_fix import find_editor
        ed = find_editor(ver)
        if not ed:
            return None
        exe = ed / "Unity.exe" if (ed / "Unity.exe").exists() else ed / "MacOS" / "Unity"
        return exe if exe.exists() else None

    def _unity_check(self, task: dict) -> dict | None:
        """Compile + tests + scripted Play Mode run, in the open Editor when there is one, else in batch mode."""
        st = self.state["settings"]
        if not st.get("unity_check"):
            return None
        scenario = unity_run.scenario_for(self.project, task["id"])
        self.activity = "Unity: compile, test, chạy thử"
        try:
            res = unity_run.run_check(self.project, self.dir / "logs", smoke=bool(st.get("play_smoke", True)),
                                      scenario=scenario, size=unity_run.shot_size(self.ws), exe=self._unity_editor(),
                                      holder=self, say=lambda m: self.chat("system", m))
        finally:
            self.activity = ""
        smoke = res.get("smoke")
        if smoke:
            shots_dir = self.dir / "shots"
            shots_dir.mkdir(exist_ok=True)
            names = []
            for i, f in enumerate(smoke.get("shots", [])):
                dst = f"t{task['id']}_r{self.state.get('round', 0)}_{i}.png"
                shutil.copyfile(f, shots_dir / dst)
                names.append(dst)
            smoke["shots"] = names
            smoke["scenario"] = scenario.name if scenario else None
        return res


def _activity(chunk: str) -> str:
    """Last tool use / command / message in a chunk of agent JSONL output, as one short line."""
    last = ""
    for line in chunk.splitlines():
        if not line.startswith("{"):
            continue
        try:
            d = json.loads(line)
        except ValueError:
            continue
        it = d.get("item") or {}
        if it.get("type") == "command_execution" and it.get("command"):  # codex
            cmd = it["command"]
            m = re.search(r"-Command '(.*)'", cmd)
            last = "chạy " + (m.group(1) if m else cmd)
        elif it.get("type") == "mcp_tool_call":
            last = f"gọi MCP {it.get('tool', '')}"
        elif it.get("type") == "agent_message" and it.get("text"):
            last = it["text"]
        elif d.get("type") == "assistant":  # claude
            for c in d.get("message", {}).get("content", []):
                if c.get("type") == "tool_use":
                    inp = c.get("input") or {}
                    target = inp.get("file_path") or inp.get("pattern") or inp.get("topic") or inp.get("question") or ""
                    last = f"{c.get('name')} {Path(str(target)).name if inp.get('file_path') else target}".strip()
                elif c.get("type") == "text" and c.get("text", "").strip():
                    last = c["text"].strip()
    return last.replace("\n", " ")[:200]


_studios: dict[str, Studio] = {}
_studios_lock = threading.Lock()


def get_studio(ws: Path) -> Studio:
    key = str(Path(ws).resolve())
    with _studios_lock:
        if key not in _studios:
            _studios[key] = Studio(Path(ws))
        return _studios[key]
