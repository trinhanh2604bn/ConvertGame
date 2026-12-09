# ConvertGame (MVP)

Tách và lập danh mục asset từ APK **của các game công ty mình sở hữu**. Kế hoạch đầy đủ: [PLAN.md](PLAN.md).

MVP hiện làm được:
- Nạp `.apk / .xapk / .apks / .apkm / .obb` (gộp split APK + OBB, chống zip-slip).
- Nhận diện engine: Unity (IL2CPP/Mono, version, bundle mã hoá, Addressables), Unreal, Cocos JS/Lua, Godot, Flutter, GameMaker, Defold, libGDX.
- **Unity (UnityPy):** Texture2D/Sprite → PNG, AudioClip → WAV, Mesh → OBJ, TextAsset, Font, MonoBehaviour (có typetree) → JSON, liệt kê AnimationClip.
- **Mọi engine:** copy file media rời (ảnh, audio, video, font, model, data, Spine/Live2D/DragonBones). Wwise/FMOD/CRI được giải mã nếu có `vgmstream-cli`.
- Gắn nhãn audio voice/bgm/sfx/ui theo heuristic, xuất `manifest.json` và `report.html` (gallery ảnh, nghe audio).
- **AssetRipper 2.0.0** (Unity): dựng lại project Unity trong `workspace/<game>/unity_project/ExportedProject` gồm scene, prefab, AnimationClip/AnimatorController, material, shader, script C# (IL2CPP: chỉ có tên class/field/method, thân hàm rỗng). Cài theo [tools/README.md](tools/README.md); bỏ qua bằng `--no-assetripper`.

Đã thử với Kitty Jam 0.9.3 (Unity 2022.3.50f1 IL2CPP): 2954 mục trong manifest, 2 scene, 146 prefab, 648 script, 0 lỗi, khoảng 85 giây.

Chưa có (theo lộ trình trong PLAN.md): Cpp2IL/Il2CppDumper riêng, jadx, AI phân loại, extractor cho Unreal/Cocos/Godot, nhánh NodeCanvas.

## Cấu hình API key (`.env`)

Mở file `.env` ở thư mục gốc project (tạo từ `.env.example`) và điền key:

```
GEMINI_API_KEY=...        # gắn nhãn audio, GDD, Rule spec, xem video
ANTHROPIC_API_KEY=...     # GDD, Rule spec, xem khung hình (cần `uv sync --extra ai`)
```

`convertgame` tự nạp `.env` mỗi lần chạy; key đặt trong terminal sẽ được ưu tiên hơn. `.env` đã nằm trong `.gitignore`, đừng gửi file này cho người khác. Sửa `.env` xong thì tắt rồi chạy lại `uv run convertgame ui`.

## Giao diện web (khuyên dùng)

Luồng Studio có **Prompt Writer**: sau kế hoạch PM được duyệt, agent này viết
prompt gọn cho Dev bằng skill riêng; Tester, Unity và PM review giữ nguyên.
Agent thay lượt soạn chỉ dẫn cũ, dùng phiên độc lập để giảm lịch sử đầu vào.
Xem [thiết kế và nguồn nghiên cứu](docs/PROMPT_WRITER.md).

Kế hoạch ưu tiên một task lớn với các milestone nội bộ: Dev/Tester hoàn thành toàn
phạm vi rồi PM review, thay vì review từng chỉnh sửa nhỏ. Thao tác Studio
`batch-remaining` gộp các task chưa bắt đầu, giữ nguyên mọi tiêu chí và bản lưu các
task nguồn; task đang làm và quảng cáo/IAP cần producer duyệt được giữ riêng.

Khôi phục giao diện dùng skill `unity-visual-reconstruction`: tra asset bằng contact
sheet, xác nhận prefab/camera/bố cục, chụp cùng màn và trạng thái, rồi PM xem ảnh
ORIGINAL/CURRENT/DIFF. Task UI có ảnh gốc chưa được xác minh hoặc còn lệch sẽ chưa
được duyệt. Xem [quy trình và nghiên cứu nguồn mở](docs/VISUAL_RECONSTRUCTION.md).

Studio chuyển Dev/Tester sang Codex khi Claude hết quota hoặc không khởi động được do
`org_config_required_unavailable` hay session resume không tồn tại. Lỗi hiển thị chi tiết
từ `errors`; session mất được bỏ để không lặp lại. Sau 15 phút, Studio thử lại Claude
ở lượt kế tiếp và quay về khi thành công. Lỗi quyền truy cập và lỗi thực thi khác vẫn
được báo riêng, không tự coi là quota.

```bash
uv run convertgame ui
```

Mở http://127.0.0.1:7860:
- Kéo thả `.apk/.xapk/...` hoặc dán đường dẫn file trên máy → theo dõi tiến độ và log.
- Xem asset theo nhóm (Sprite, Texture, Nhạc nền, SFX, Voice, Âm UI, Font, Model, Animation, Data, Scene, Prefab), tìm theo tên hoặc đường dẫn Unity, nghe audio ngay trên lưới.
- Bấm một asset để xem lớn: **Tải về**, **Copy ảnh** (dán thẳng vào Photoshop/Figma), **Copy nội dung** (JSON/text), **Copy đường dẫn**.
- Giữ Ctrl rồi bấm để chọn nhiều → **Tải mục đã chọn**; hoặc **Tải cả mục** đang xem, **Tải GamePack** (tất cả), **Tải Unity Project**, **Mở thư mục**.

### AI gắn nhãn audio (tuỳ chọn, Gemini free tier)

Lấy API key ở Google AI Studio, đặt vào biến môi trường của **phiên terminal** rồi mở giao diện (không ghi key vào file trong repo):

```powershell
$env:GEMINI_API_KEY = "<key của bạn>"; uv run convertgame ui
```

Trong giao diện bấm **🤖 AI nghe & gắn nhãn audio**: Gemini nghe từng file (cắt 30 giây đầu), gắn Nhạc nền/SFX/Voice/Âm UI kèm mô tả ngắn. Nhãn bạn tự sửa (bấm vào audio → chọn nhãn) được giữ nguyên, AI không ghi đè. Đổi model bằng `GEMINI_MODEL`.

### 📜 Code & GDD

Nút **📦 Tải toàn bộ nguyên liệu** ở thanh trên tải một ZIP gồm asset gốc/vẽ lại,
code trích xuất, Unity export, code project đang dựng (nếu có), GDD, rule spec,
game feel, brief, video/ảnh tham chiếu và nghiên cứu hiện có. Mỗi lượt tải lấy dữ liệu
hiện tại; không kèm cache Unity, lịch sử Git hoặc trạng thái tài khoản.

Bấm **📜 Code & GDD** trên trang game:
- **Game digest** (`workspace/<game>/game_digest.md`): tóm tắt mọi thứ tool biết. Gồm scene và prefab kèm dữ liệu component (ví dụ `HeartManager(totalHeartCount=5)`); bảng **level** (mỗi level một dòng: số hộp, số màu, số item…); script được dùng; audio; code map; tên asset. Tool tạo file này tự động, không cần AI.
- **Code map** (`code/code_map.md`): class của game (đã bỏ engine/SDK) kèm field, method và RVA, lấy bằng Il2CppDumper.
- **GDD** (`gdd.md`): AI đọc digest và viết tài liệu thiết kế tiếng Việt. Bấm **✨ Viết bằng Claude** (cần `ANTHROPIC_API_KEY` và `uv sync --extra ai`; model `claude-opus-5-5`, có cơ chế dự phòng phía server khi bị từ chối) hoặc **💎 Viết bằng Gemini** (cần `GEMINI_API_KEY`).
- **CodePack** (zip): digest, GDD, `dump.cs`, `script.json` + `il2cpp.h` + script nạp vào Ghidra/IDA, các chuỗi chữ, và script C# khung (AssetRipper).

Game IL2CPP không khôi phục được thân hàm. Hãy dùng GDD và code map để viết lại; khi cần chi tiết một hàm thì mở Ghidra theo RVA.

### 🧩 Unity project mở sạch lỗi

Với game Unity, AssetRipper xuất các package của Unity (URP, uGUI, TextMeshPro, 2D Animation, Burst, Purchasing…) thành **DLL khung rỗng**, nên project mở ra bị hồng và mất tham chiếu. ConvertGame tự sửa ngay sau bước AssetRipper:
- Chuyển các DLL đó ra `_convertgame_removed/` và thêm package thật vào `Packages/manifest.json`. Phiên bản lấy theo thứ tự: Editor đúng bản đã cài trên máy → bảng có sẵn cho các bản LTS → kho của Unity.
- Bỏ bản shader hỏng của package (sẽ gán lại theo tên).
- Tính `fileID` mà Unity dùng cho script trong DLL (MD4) để biết mỗi tham chiếu trong scene/prefab là class nào.
- Thêm `Assets/ConvertGame/Editor/ConvertGameFixer.cs` (assembly riêng). Lần đầu mở project, script này trỏ lại tham chiếu script sang package thật, import TMP Essential Resources nếu thiếu, gán lại shader và đặt URP asset. Có thể chạy lại bằng menu **ConvertGame → Fix project references**.
- Xuất dữ liệu level: mỗi level một file `output/levels/<Level>.json` (đối tượng, vị trí, dữ liệu component; tham chiếu đổi thành tên đối tượng), vào GamePack ở `Data/Levels/`.

Đã thử với Kitty Jam trên Unity 6000.6 ở chế độ không giao diện: 648 script game biên dịch 0 lỗi, tham chiếu uGUI/TMP/URP được trỏ lại. Còn lại cần làm tay: thay DLL bên thứ ba (DOTween, Odin, Spine, NiceVibrations…) bằng bản thật; logic game phải viết lại (xem GDD).

### 🎮 Rule & Feel

Tab **🎮 Rule & Feel** (tự tính sau mỗi lần tách game Unity, bấm **↻ Đo lại** để tính lại):
- **Game feel đo từ dữ liệu gốc** (`feel.md`, `feel_profile.json`, đồ thị trong `output/feel/`):
  - Tham số thời gian/chuyển động mà designer đã chỉnh (Duration, Delay, Speed, Scale…).
  - Đường cong AnimationCurve được tính lại và phân loại: ease-in/out, back (kèm % vượt), bounce, pulse.
  - Animation clip: punch scale, xoay, lật frame.
  - Các kênh phản hồi: rung, particle, sự kiện âm thanh, hiệu ứng có tên, thư viện tween/feedback.
  - Chưa có tool mã nguồn mở nào *đo* được game feel (MMFeedbacks, Juicee… chỉ dùng để tạo hiệu ứng), nên đây là phần tự xây.
- **Đường cong độ khó** (`difficulty.json`, `output/feel/difficulty.png`): mỗi level thành một bộ đặc trưng. Đặc trưng nào tăng theo thứ tự level (Spearman ρ ≥ 0.5) được coi là yếu tố tạo độ khó; điểm độ khó là trung bình chuẩn hoá của chúng. Tool đánh dấu level đột biến và level nghỉ. Cách làm theo hướng ước lượng độ khó puzzle dựa trên đặc trưng level.
- **Rule spec (AI)** (`rules_spec.json/.md`): bộ luật có cấu trúc theo kiểu VGDL (thực thể, thao tác, luật khi → thì, thắng/thua, kinh tế, tiến trình, feel, câu hỏi mở). Mỗi luật có bằng chứng và độ tin cậy. Dùng Claude hoặc Gemini.
- **Phân tích video gameplay** (`videos/<tên>/analysis.md`): ffmpeg đo nhịp độ (số lần chuyển cảnh và số sự kiện âm thanh mỗi phút). Gemini xem video (tự thu nhỏ để gửi kèm), hoặc Claude xem các khung hình chính. Kết quả gồm luật quan sát được, các khoảnh khắc feel có mốc thời gian, luồng màn hình, và câu trả lời cho câu hỏi mở của rule spec.

Kitty Jam: tween 0,07–1s (trung vị 0,35s); popup dùng đường cong back vượt 12,4%; mèo bay vào lồng 0,25s, mỗi con trễ 0,08s; 18 sự kiện âm thanh; DOTween + NiceVibrations. Độ khó tăng từ 5 lên 100 theo số màu, số lồng ẩn và số hộp; level nghỉ là 6, 11, 13, 21.

### 🪄 Ảnh → Asset (NodeCanvas)

Dùng khi không tách được asset từ file game (bị mã hoá, tải từ server, engine chưa hỗ trợ), hoặc muốn tách từng vật thể khỏi ảnh chụp màn hình / key art.

1. `uv sync --extra nodecanvas`, mở `convertgame ui`, vào tab **🪄 Ảnh → Asset**, rồi bấm **🔑 Đăng nhập NodeCanvas**. Đăng nhập bằng tài khoản Google mà admin NodeCanvas đã mời; chỉ cần làm một lần. Token chỉ lưu trên máy ở `~/.convertgame/nodecanvas_auth.json`, không nằm trong repo.
2. Kéo thả ảnh chụp màn hình, hoặc chọn một texture đã tách (hay bấm **🪄 Tách bằng NodeCanvas** trong cửa sổ chi tiết của ảnh). Ghi gợi ý ngắn về game rồi bấm **🚀 Chạy NodeCanvas**.
3. Tool gọi NodeCanvas qua MCP: tạo project → tải ảnh lên → nhận diện vật thể → cắt và AI kiểm tra → vẽ lại asset sạch (tốn quota provider) → tải về.
4. Tool tự xoá quầng sáng mà AI để lại quanh vật thể rồi cắt sát khung. Phần trong suốt thật bên trong vật thể (như lòng bong bóng) được giữ nguyên; bản gốc nằm trong `regenerated/raw/`. Asset vào mục **🪄 Vẽ lại (AI)** và GamePack `Regenerated/` với `origin: regenerated`, nên không lẫn với asset gốc.

Đã thử với `splash.png` của Kitty Jam: nhận diện ra mèo con, bong bóng, bong bóng nhỏ, giường, lồng; vẽ lại 5 asset sạch trong khoảng 5 phút.

### Định dạng GamePack (zip)

```
GamePack/
  Sprites/            PNG nền trong suốt, cắt đúng khung gốc; sprite cùng atlas nằm chung thư mục con
    *.png.meta        cho Unity: giữ pivot, viền 9-slice, Pixels Per Unit khi kéo vào Assets/
    _sprites.json     cùng thông tin đó cho Godot/Cocos/engine khác
  Textures/           PNG texture gốc (atlas, nền, UI)
  Audio/Music|SFX|Voice|UI|Raw   OGG Vorbis (mặc định) hoặc WAV gốc (chọn trên giao diện)
  Fonts/  Models/  Data/ (MonoBehaviour/ = JSON)
  Animations/sprite_frames/      GIF xem trước animation frame-by-frame (clip Unity + chuỗi tên _01, _02…)
  Animations/<spine|live2d|dragonbones|unity_clip_yaml|...>/
  assets.csv          tên, nhóm, kích thước, thời lượng, pivot, 9-slice, PPU, atlas, mô tả AI, đường dẫn Unity gốc
  README.txt
```
Kéo thẳng các thư mục vào `Assets/` của Unity, `res://` của Godot hoặc `assets/` của Cocos.

## 🧺 Nguyên liệu làm game (tab mới)

Ngoài ảnh/audio/level, tool gom thêm những thứ team cần để làm lại game, rồi chấm **có / thiếu một phần / thiếu**:

| Nhóm | Lấy được gì | Từ đâu |
|---|---|---|
| App | tên, package, version, hướng màn hình, Android SDK min/target, quyền, **icon** (cả adaptive icon) | `AndroidManifest.xml` + `resources.arsc` của APK gốc (parser riêng `convertgame/axml.py`, không cần thư viện ngoài) |
| SDK | quảng cáo/mediation, analytics, attribution, IAP, haptics, tween, localization… kèm bằng chứng | tên file trong APK, component trong manifest, tên DLL, file config |
| Kiếm tiền | dạng quảng cáo, IAP catalog, product id trong code, config của publisher (key bí mật được che) | `assets/**.json`, `IAPProductCatalog.json`, string literal của IL2CPP |
| UI | toàn bộ chữ trên UI (`ui_texts.csv`), font từng nhãn, màu chữ, độ phân giải Canvas, size camera | prefab/scene của AssetRipper |
| Đa ngôn ngữ | ngôn ngữ + bảng dịch (`localization.csv`) | I2 Localization (`I2Languages.asset`) hoặc CSV |
| Art style | bảng màu 12 màu (`palette.png`, bấm để copy hex) | sprite đã tách |
| VFX | từng particle system: lifetime, speed, size, rate, burst, loop | prefab/scene |
| Project | orientation, color space, layer, sorting layer, tag, gravity 2D, fixed timestep | `ProjectSettings/` |
| Code | ứng viên tên sự kiện analytics, khoá lưu dữ liệu | string literal |

Kết quả: `kit.md`, `kit.json`, thư mục `output/kit/`, và thư mục `Kit/` trong GamePack. Font mà UI dùng nhưng game không kèm TTF
(TextMeshPro chỉ đóng gói atlas SDF) được liệt kê riêng để đi tìm lại. Những thứ không nằm trong APK (store listing, giá IAP,
sự kiện analytics chính xác) được ghi rõ là cần lấy từ Google Play Console / dashboard.

## Giao diện 3 giai đoạn

1. **Trang chủ**: danh sách project (icon, engine, đang ở giai đoạn nào, tiến độ build) + nút **＋ Tạo project mới** (kéo thả APK hoặc dán đường dẫn).
2. **Trang project** có sidebar: *Nguyên liệu* (Asset, Checklist, Rule & Feel, Code & GDD, Ảnh → Asset) → *Chốt* (📋 Overview) → *Build*.
   **📋 Overview** (nút góc phải trên) gom mọi nguyên liệu vào một trang và cho sửa: mục tiêu, phạm vi kiếm tiền, từng luật (khi → thì,
   bỏ/giữ), điều kiện thắng/thua, số liệu khởi đầu, thông số game feel, câu hỏi mở, GDD. **✅ Chấp nhận & mở Build** ghi `brief.md`
   (tài liệu ưu tiên cao nhất cho các agent) và mở tab Build.
3. **🏗️ Build**: thanh tiến độ + các bước của task hiện tại (PM viết chỉ dẫn → Dev code → Tester viết test → Unity compile + test → PM review),
   checklist task (kết quả từng vòng, commit), đội build (agent nào đang làm, số lượt/chi phí), chất lượng (compile, test, commit gần đây),
   thẻ 🙋 quyết định và phòng chat có bộ lọc.

**Agent Tester** (Claude thứ hai): viết Editor test `[StudioTest]` trong `Assets/Editor/ConvertGameStudio/Tests/`; file nó sửa ngoài thư mục
này bị hoàn tác tự động. Unity batchmode chạy `ConvertGameStudio.StudioTestHarness.RunAll`, kết quả test được đưa cho ChatGPT khi review;
test lỗi thì không duyệt (trừ khi ChatGPT kết luận test sai, lúc đó Tester sửa test).

## Tool & skill bên ngoài đã đưa vào bước Build

| Ý tưởng lấy từ | Đã tích hợp thế nào |
|---|---|
| Unity MCP server (vào Play Mode, chụp Game View, đọc console) | **Chạy thử Play Mode trong batchmode** (`convertgame/unity/StudioPlaySmoke.cs`): sau khi compile sạch, Unity mở scene đầu, chạy 8 giây, ghi lỗi runtime và chụp 2 ảnh (kể cả UI overlay). Ảnh được đính kèm cho ChatGPT khi review và hiện trong chat / mục Chất lượng. Không cần mở Unity Editor. |
| Skill pack cho Claude Code (unity-claude-skills, unity-ai-workflow, plugin Unity chính thức) | **Skill cho Dev & Tester** trong `convertgame/playbooks/` (5 skill viết riêng cho project tách từ IL2CPP), tự cài vào `.claude/skills/` của project build. Muốn dùng skill pack ngoài: thả thư mục có `SKILL.md` vào `ConvertGame/skills/`. |
| Unity Test Framework / AltTester | Agent Tester + harness `[StudioTest]` chạy bằng `-executeMethod` (không phụ thuộc package test). |
| OpenUPM / UPM git URL | **Cố vấn thư viện**: checklist và `kit.md` liệt kê DLL bên thứ ba đang là khung rỗng (DOTween, Odin, Spine, NiceVibrations, UI Extensions, NavMeshComponents), hậu quả và cách lấy bản thật. Việc cài (liên quan giấy phép) do bạn quyết định. |

Chưa tích hợp (cần Unity Editor mở sẵn hoặc Unity 6+): điều khiển Editor trực tiếp qua Unity MCP, plugin Unity chính thức cho Claude Code.

### Bộ skill của repo

Skill sửa tool nằm ở `.claude/skills/convertgame-maintenance/`; `CLAUDE.md` và `AGENTS.md` ở root hướng agent đến đúng workflow.
Sáu skill cho game Unity được duy trì trong `convertgame/playbooks/`, gồm luồng task/bàn giao, khôi phục IL2CPP,
kiến trúc puzzle, game feel, debug runtime và test Editor. Studio cài cùng nguồn và reference vào cả
`.claude/skills/` (Claude) và `.agents/skills/` (Codex) của project build; đồng bộ lại trước lượt code.
Gói bổ sung đặt trong `skills/<name>/` như trước. Đọc [nghiên cứu và cách kiểm tra](docs/SKILL_RESEARCH.md).

```powershell
.venv/Scripts/python.exe scripts/validate_skills.py
```

### Agents tự phối hợp xử lý

Mặc định bật **Agents tự phối hợp** trong Tuỳ chọn Build. Dev/Tester/PM có thể dùng MCP `propose_solution`
để gửi vấn đề, bằng chứng, cách sửa và cách kiểm chứng cho nhau; người nhận đọc ở lượt tiếp theo.
PM chuyển review chưa duyệt thành phương án cho Dev/Tester xử lý ngay trong task/brief đã duyệt.
Đến mốc `max_rounds`, PM xem lại phương án kỹ thuật thay vì hỏi producer ngay; mặc định có thêm 2 lượt
đổi phương án (`auto_recovery_cycles`), mỗi lượt tối đa `max_rounds` vòng sửa. Hết giới hạn thì báo cáo và tạm dừng,
không tự hạ tiêu chí hay lặp vô hạn. Bấm Tiếp tục cho phép một đợt thử có giới hạn mới.
Đổi luật/phạm vi, chi phí/ngân sách, giấy phép, phát hành hay hành động khó hoàn tác vượt quyền vẫn hỏi producer.
Tắt tự phối hợp sẽ giữ luồng hỏi người khi đạt số vòng sửa như trước. Quyết định đang chờ từ lượt cũ không tự được trả lời.

## Giao tiếp giữa các agent (skill studio-protocol)

Chuyển thể từ `.skills/SKILL.md` (orchestrate) và `.agents/implementer.md` cho quy trình build game (hai file gốc giữ nguyên):

- **Hai giọng**: với producer, mỗi tin mở đầu 2–5 dòng tiếng Việt thân thiện (1 emoji, nói điều thay đổi với người chơi, ghi nhận
  đồng đội, góp ý kèm bằng chứng); giữa các agent dùng khối cố định **TASK / RESULT / FIX**. Giao diện vẽ các khối thành thẻ gọn.
  Khi bạn nhắn vào chat, PM mở đầu bằng "Mình hiểu: … · Sẽ không làm: … · Còn chưa rõ: …".
- **TASK** do studio dựng từ chỉ dẫn PM: phạm vi, điều cấm, các bước, `done_when` (điều kiện kiểm chứng được: test đạt, bước
  kịch bản đạt, ảnh giống ref ≥ 70%, giá trị feel không đổi) và độ khó (hard → Dev dùng model mạnh hơn).
- **RESULT** ở cuối báo cáo Dev/Tester: status, file đã sửa, bằng chứng, rủi ro, câu hỏi chặn, friction.
- **FIX** từ review: finding `blocking` (bắt buộc sửa) hoặc `judgement` (gợi ý; chỉ còn judgement thì task được duyệt),
  `preserve` (phải giữ nguyên), `validate` (kiểm tra phải chạy lại).
- Sau 2 vòng chưa duyệt: thử lại bằng **phiên mới** với RESULT trước làm `prior`, model lên một bậc, giữ code đã làm.
- **Bài học**: friction và lỗi blocking được ghi vào `lessons.md` (trong project và mục 📝 của tab Build); PM và Dev đọc trước
  mỗi task. Sửa chính quy trình (skill, rule, cài đặt) vẫn cần producer đồng ý.

## Tích hợp Claude-Code-Game-Studios và quay lại bước nguyên liệu

- `scripts/import_ccgs.py <clone>` nhập kiến thức chuyên môn của 13 agent từ
  [Claude-Code-Game-Studios](https://github.com/Donchitos/Claude-Code-Game-Studios) (MIT) vào skill `game-specialists`
  (Unity, UI, gameplay, technical art, âm thanh, level, kinh tế, hiệu năng, đa ngôn ngữ, QA, phát hành). Bỏ phần quy trình
  hỏi-người-dùng của bản gốc (studio chạy tự động, quyết định đi qua thẻ 🙋). Kèm các rule đã điều chỉnh cho bản sao: sửa
  scene/prefab an toàn khi Unity đang mở, chuẩn test (phải thấy test fail trước khi tin), dữ liệu có ý nghĩa rõ.
- Studio tự chọn tối đa 3 chuyên gia theo nội dung task và ghi vào chỉ dẫn cho Dev / Tester.
- **Quay lại bước nguyên liệu**: Dev, Tester hoặc PM gọi MCP `request_ingredient` khi thiếu thông tin. `ask`: AI tra toàn bộ
  bằng chứng (rule spec, phân tích video, GDD, kit, digest, code map) và trả lời có trích nguồn; `video`: Gemini xem lại video
  gốc; `rules`: tạo lại rule spec; `remeasure`: đo lại feel/độ khó/level/kit/digest; `screens`: tách lại màn hình. Kết quả lưu ở
  `workspace/<job>/research/` và `Docs/ConvertGame/research/`, báo trong chat (tối đa 12 yêu cầu mỗi bản build). Việc chỉ
  producer làm được (quay video mới, font gốc, quyết định kinh doanh) vẫn hỏi bạn qua thẻ 🙋.

## Bản sao y chang và game hoàn chỉnh

- Skill cho đội build: `faithful-clone` (bản sao y chang: thứ tự nguồn bằng chứng, dùng hết nguyên liệu, khớp từng màn hình,
  copy toàn bộ game feel, xin asset thiếu qua NodeCanvas) và `complete-game-qa` (chơi được từ đầu đến cuối, mọi popup,
  lưu tiến trình, đa ngôn ngữ, không lỗi runtime, hiệu năng, bản phát hành).
- **🎯 Độ giống game gốc** (tab Build) = giao diện 20% (so ảnh với video) + nguyên liệu 15% + luật có test 15% (test tên `R3_…`)
  + game feel 20% (giá trị serialized so tự động với bản gốc, âm thanh sự kiện đã phát) + code đã khôi phục 20% (hàm khung rỗng
  đã có code thật) + PM đánh giá 10%.
- Kịch bản chạy thử có thêm `call` (chạy bot/hàm của Tester, hỗ trợ IEnumerator), `wait_for`, `expect_gone`, `clear_prefs`,
  `load_scene`; lần chạy ghi thêm hiệu năng (fps trong Editor, khung chậm nhất, bộ nhớ), scene và popup đã mở.
- **📦 Build bản chơi thử**: nút Windows (.exe) và Android (.apk, cần module Android Build Support trong Unity Hub); tên, package,
  phiên bản lấy từ mục 📱 Bản phát hành trong Overview. Kết quả ở `workspace/<job>/build/out/<target>/`.
- MCP `request_asset`: agent khoanh vùng vật thể trên ảnh gốc → studio cắt ảnh → NodeCanvas vẽ asset → `Assets/ConvertGame/Regenerated/`.

## Màn hình tham chiếu từ video và "dùng hết nguyên liệu"

- Tải video gameplay ở **🎮 Rule & Feel**: ngoài phân tích AI, tool tách **từng màn hình khác nhau** (`convertgame/screens.py`):
  lấy mẫu 2 khung/giây, nhận ra màn mới bằng difference hash + lưới màu (popup làm tối màn hình cũng bắt được), gộp các
  trạng thái của cùng một màn (bàn chơi ở vị trí khác nhau) bằng độ giống ảnh, bỏ khung chuyển cảnh. Mỗi màn giữ một ảnh
  gốc độ phân giải cao + vài ảnh trạng thái. AI (Gemini/Claude) mô tả bố cục từng phần tử, chữ, và đoán sprite gốc được dùng.
  Kết quả: `ui_reference.json/.md` (id `ref_01`…), hiện ở Rule & Feel, Overview và tab Build. Nút **↻ Tách lại màn hình**.
- Studio chép ảnh vào project (`Docs/ConvertGame/reference/ref_XX.jpg`, `reference.md`) cùng `ingredients.md` (mọi âm
  thanh, sprite, VFX, animation, chữ UI, font, level phải dùng) và asset AI vẽ lại (`Assets/ConvertGame/Regenerated`).
  PM phải gán mỗi màn hình tham chiếu cho một task ("giống ref_XX") và có task cho mọi nhóm nguyên liệu.
- **Đo thật lúc chạy thử**: Unity ghi lại âm thanh đã phát, sprite/VFX/animation/chữ/font đã hiện, object gốc của scene.
  Studio cộng dồn qua các lượt (`build/runtime_seen.json`) và chấm **% giống** giữa ảnh chạy thử và ảnh gốc
  (`build/ref_matches.json`; Tester đặt tên ảnh `ref_XX` để so đúng màn). Reviewer nhận cặp ảnh gốc/bản làm lại kèm %
  và danh sách nguyên liệu chưa dùng. Hết kế hoạch mà còn thiếu: thẻ 🙋 hỏi bạn có lập thêm task không.
- **So từng phần tử giao diện (OpenCV, `convertgame/uimatch.py`)**: sau khi tách màn hình, tool tìm vị trí sprite gốc trên
  từng ảnh video (template matching có mask) và ghi các hộp vị trí vào `ui_reference.json` / `reference.md`. Ảnh chạy thử
  được chụp đúng tỉ lệ màn hình của video (ví dụ 441x960 cho video 720x1568). `unity_check` trên ảnh tên `ref_XX` báo
  từng phần tử lệch bao nhiêu px, to/nhỏ bao nhiêu %, thiếu phần tử nào, kèm ảnh ghép `uicmp_*.png` (gốc | bản làm lại |
  khác nhau). Nếu gần như không sprite APK nào xuất hiện trong video, tool cảnh báo **video là phiên bản khác APK**: lúc
  đó không thể giống y chang bằng asset hiện có, bạn cần chọn hướng đi.

## Game feel phần physics và chuyển động đo từ video

- **Physics gốc** (`convertgame/physics.py` → `physics.json`, `physics.md`): đọc Physics2DSettings/DynamicsManager
  (gravity, iterations, sleep), TimeManager (fixed timestep), vật liệu physics (friction, bounciness) và mọi
  Rigidbody/Collider/Joint/Effector trong prefab/scene, gộp cấu hình giống nhau (ví dụ "ItemContainer Rigidbody2D x887:
  drag 4, gravityScale 0.8"). Kèm field physics trong code (giá trị gán bằng code đã mất khi IL2CPP) và hệ quả để đối
  chiếu (gia tốc rơi, vận tốc rơi tối đa). Chạy cùng bước đo feel (↻ Đo lại ở 🎮 Rule & Feel).
- **Chuyển động đo từ video** (`convertgame/motion.py` → `videos/<id>/motion/motion.json`, `motion.md`): theo dõi vật
  thể qua từng khung hình bằng hiệu ba khung hình liên tiếp. Optical flow đã thử nhưng mất dấu sprite nhỏ bay nhanh
  trên nền rối. Mỗi chuyển động được đo thời lượng, quãng, tốc độ đỉnh, ease gần nhất theo tên DOTween (kèm % đồng
  thuận), độ vượt và gia tốc (unit/s² theo camera ortho). Các chuyển động giống nhau được gộp theo hướng và tầm
  ("xa" thường là tween do code, "gần" là physics). Tự chạy khi tải video và khi bấm ↻ Đo lại.
- Studio chép `physics.md`, `motion.md` cho agent. Hai nguồn này thành nguồn bắt buộc `physics` và `motion`.
  `feel_checklist.md` có thêm mục Physics và Chuyển động. Skill `game-feel-juice` dặn giữ nguyên physics và dùng thời
  lượng/ease đo được. Điểm "Game feel giữ nguyên" so từng giá trị physics của bản build với bản gốc.

## Asset từ AssetRipper khi UnityPy không đọc được, và audio feel

- **Vì sao có game không thấy ảnh** (ví dụ Smash Fest, Unity 2022.3.62f3): UnityPy đọc 10 931 object nhưng chỉ xuất
  được 2, còn ảnh không giải mã được thì bị bỏ qua mà không báo lỗi. Tab Asset lại chỉ lấy từ UnityPy, trong khi
  AssetRipper vẫn xuất đủ 436 texture, 364 sprite, 27 âm thanh và 294 mesh vào project Unity.
- **Sửa** (`convertgame/extractors/ripper_media.py`): sau AssetRipper, tool tự bổ sung vào manifest những gì UnityPy
  thiếu:
  - texture PNG;
  - sprite, cắt từ texture theo `m_Rect` và GUID;
  - audio, có nhãn bgm/sfx/ui và độ dài;
  - font;
  - mesh chuyển sang OBJ, gồm cả mesh nén `m_CompressedMesh`.

  Bước này chạy lại nhiều lần không bị trùng. Với workspace đã trích xuất, chạy
  `repair_workspace(ws)`; không cần APK gốc. UnityPy giờ cũng báo rõ số ảnh không giải mã được và định dạng của chúng.
- **Audio feel** (`convertgame/audio_feel.py` → `audio_feel.json`, `audio_feel.md`):
  - mỗi clip: độ dài, peak/RMS dB, độ to so với clip to nhất, attack/tail (ms), độ sáng (Hz);
  - nhạc: BPM và có lặp mượt không;
  - bảng **sự kiện → âm thanh**, lấy từ bảng âm thanh của game, tên sự kiện dịch từ enum trong dump IL2CPP
    (ví dụ `AudioType.CannonShoot = 4 → Cannon.ogg`);
  - cấu hình AudioSource, AudioMixer;
  - cảnh báo audio middleware (FMOD/Wwise/CRI) kèm công cụ tách (vgmstream, python-fsb5, wwiser).

  Kết quả này là nguồn bắt buộc `audio`, có trong feel_checklist, skill `game-feel-juice` và thẻ 🔊 ở tab Rule & Feel.
- **Vật thể 3D ghép sẵn** (`convertgame/models.py`): vật thể trong game 3D (ví dụ cái lon của Smash Fest) là một
  prefab ghép từ mesh, material và texture, không phải một file riêng. Nếu chỉ liệt kê từng mảnh thì không nhận ra
  được vật thể. Tool ghép từng prefab có MeshRenderer/SkinnedMeshRenderer:
  - vị trí, xoay, tỉ lệ theo cây cha-con;
  - mesh thường hoặc nén;
  - texture chính và màu của material.

  Kết quả là một **GLB có texture** (mở được bằng Unity, Blender, trình xem web) kèm ảnh xem trước 3/4.
  Trong tab Asset, các vật thể này nằm ở nhóm **🎯 Vật thể 3D**; bấm vào để xoay xem 3D. Smash Fest có 309 vật thể:
  lon trụ, lon vuông, lon nón, thùng gỗ, băng, pháo…
- **Lấy hết mọi loại asset** (`import_rest` trong `ripper_media.py`): ngoài ảnh, sprite, audio, font, mesh, tool còn
  nạp:
  - dữ liệu Resources: JSON/TXT/bytes, có nhãn **level** / config;
  - ScriptableObject (dữ liệu game, bảng âm thanh…);
  - **material**, kèm ảnh xem trước dạng quả cầu;
  - shader, vật liệu physics, dữ liệu ánh sáng, AudioMixer, SpriteAtlas, Timeline.

  Prefab có ParticleSystem được gắn nhãn **VFX**. Tab Asset có thêm các nhóm 🎨 Material, ✨ VFX, 🗺️ Level.
- **Kiểm tra độ đầy đủ** (`convertgame/audit.py` → `audit.json`, `audit.md`, mục trong Checklist nguyên liệu):
  - đối chiếu từng file AssetRipper xuất ra với danh sách asset; Smash Fest đạt 2918/2918;
  - tìm dấu hiệu nội dung nằm **ngoài APK**: Addressables/AssetBundle tải từ mạng, URL CDN trong chuỗi code,
    asset pack của Play Asset Delivery chưa tải lên, OBB.
- **Vật thể 2D ghép sẵn**: game 2D (ví dụ Kitty Jam: 7973 SpriteRenderer, không có mesh) cũng có "vật thể", là
  prefab ghép từ nhiều sprite. Tool ghép mọi SpriteRenderer đang bật của prefab:
  - vị trí, xoay, tỉ lệ theo cây cha-con;
  - pivot, PPU, lật, màu tint, chế độ sliced/tiled;
  - thứ tự vẽ theo sorting layer, order và z.

  Kết quả là ảnh PNG: con mèo, giường, bong bóng… và **ảnh toàn cảnh từng level**. Mesh dựng sẵn của Unity (Cube, Sphere,
  Capsule, Cylinder, Plane, Quad) không phải file nên AssetRipper không xuất; tool dựng lại theo đúng kích thước Unity.
- **Project cũ dùng được quy trình mới** (`convertgame/refresh.py`): manifest ghi `pipeline_version`. Project trích
  xuất bằng quy trình cũ hiện thông báo trong Checklist nguyên liệu, kèm nút **🧩 Bổ sung nguyên liệu**. Nút này chạy
  lần lượt các bước, không cần APK: nạp media → vật thể 2D/3D → feel + physics → audio feel → chuyển động/màn hình từ
  video → kiểm tra độ đầy đủ. Kết quả từng bước lưu ở `refresh.json`.
- **Cảnh báo chống nhầm phiên bản**:
  - Checklist có mục **"Video khớp phiên bản APK"**. Mục này báo đỏ khi gần như không sprite nào của APK xuất hiện
    trong video, tức art trong video không có trong APK này.
  - Trang Checklist báo khi project **tạo từ đúng file APK đã dùng cho project khác** (cùng SHA-256): asset sẽ giống
    hệt nhau.
  - Kiểm tra "nội dung ngoài APK" chỉ tính code của chính game. Bộ tải AssetBundle của engine và SDK (ví dụ
    TTPlugins của Tabtale) không còn gây báo nhầm.
- **Giữ file APK gốc**: file tải lên được chép vào `workspace/<project>/source/`, trước đây bị xoá sau khi trích xuất.
  Nhờ đó phân tích lại được, và kit lấy được icon/thông tin app.
- **Physics 3D**: giờ gộp theo cấu hình giống nhau, không phụ thuộc tên object. Ví dụ Smash Fest có 1722 component
  gộp còn 14 cấu hình. Phần "Hệ quả" nêu rõ các giá trị đã chỉnh khỏi mặc định Unity: gravity −25, solver 50/12,
  timestep 0.01 s.

## Nơi lưu project Unity và kết nối Unity Editor

- Khi bấm **✅ Chấp nhận & mở Build**, tool hỏi **nơi lưu project Unity** (gợi ý `D:\UnityProjects\<TênGame>`, có nút chọn thư mục).
  Thư mục mới chứa project Unity + git. Đổi sau: tab Build → ⚙️ Tuỳ chọn → **📁 Đổi nơi lưu project** (project được chuyển sang).
- **🎮 Mở bằng Unity** mở đúng phiên bản Unity trên project. Khi Editor đang mở, studio **tự nối với Editor** (huy hiệu
  🔗 Đã nối Unity Editor): compile, test và chạy thử diễn ra ngay trong Editor nên bạn thấy game chạy, và nhanh hơn chạy nền
  (khoảng 15–25 giây so với 80 giây). Đóng Unity thì studio tự quay về chạy nền (batchmode).
- Cầu nối là script Editor `Assets/Editor/ConvertGameStudio/Core/StudioBridge.cs` (trao đổi qua file trong `Temp/cg_bridge/`,
  không mở cổng mạng). Phần Core có asmdef riêng nên vẫn chạy khi code game đang lỗi compile.
- **Kịch bản chạy thử**: Tester viết `Tests/Task<id>Scenario.json` gồm các bước `wait`, `shot`, `tap` (theo tên GameObject),
  `tap_at` (toạ độ 0..1), `expect`, `expect_text`. Unity vào Play Mode, chạy từng bước, chụp ảnh; kết quả từng bước và ảnh
  hiện trong chat và được gửi cho ChatGPT (kèm khung hình game gốc từ video gameplay để so sánh, nếu có).
- Dev và Tester có MCP tool **`unity_check`** để tự compile + test + chạy thử và xem ảnh trước khi báo cáo.
- Claude Code hết lượt: Dev và Tester tự chuyển sang Codex, giữ code đang làm. Sau 15 phút studio thử lại Claude ở bước code kế tiếp và tự quay lại khi dùng được. PM/reviewer vẫn dùng Codex riêng ở chế độ chỉ đọc. Nếu Codex cũng hết lượt, studio **tạm dừng**; bấm ▶ Tiếp tục để chạy tiếp đúng bước dở.

## 🏗️ Build game tự động (Claude Code = dev, ChatGPT = PM/reviewer, bạn = producer)

Tab **🏗️ Build game** chạy một vòng làm game tự động trên bản sao project Unity đã tách:

1. **ChatGPT** (Codex CLI, đăng nhập bằng tài khoản ChatGPT, sandbox *chỉ đọc*) đọc `Docs/ConvertGame/` (GDD, rule spec, feel,
   kit, danh sách level) và lập kế hoạch 5–12 task → **bạn duyệt** (thẻ 🙋).
2. Với mỗi task: ChatGPT viết chỉ dẫn → **Claude Code** (CLI, chỉ được sửa file trong project, không có Bash) viết code →
   Unity compile batchmode → ChatGPT đọc `git diff` và review: **duyệt** (commit git), **sửa lại** (gửi góp ý cho Claude,
   tối đa N vòng), hoặc **hỏi bạn**.
3. Mọi quyết định của con người (phạm vi, đổi luật, art direction, kiếm tiền, cắt tính năng, thêm package trả phí…) là thẻ 🙋
   trong chat; vòng chạy dừng đến khi bạn trả lời. Hai agent còn tự gọi `ask_human` qua MCP.
4. Bạn nhắn vào chat bất cứ lúc nào: tin nhắn được đưa vào bước kế tiếp của ChatGPT/Claude. ⏸ tạm dừng / ⏹ dừng ngay / ▶ tiếp tục.

MCP server chung cho hai agent: `python -m convertgame.studio_mcp` (tool `game_context`, `ask_human`, `post_note`, `read_chat`).
Dữ liệu: `workspace/<job>/build/` (`project/` là git repo, `chat.jsonl`, `studio.json`, `logs/` chứa output thô của từng agent).

Yêu cầu: Claude Code (có sẵn khi cài app Claude / VS Code extension) và Codex CLI đã `codex login` bằng ChatGPT; Unity đúng
phiên bản để tự compile (không có thì bỏ qua bước compile). Đường dẫn khác: đặt `CLAUDE_CODE_EXE`, `CODEX_EXE` trong `.env`.
Chi phí: dùng quota gói Claude và ChatGPT của bạn.

## Chạy bằng dòng lệnh

```bash
uv sync --extra dev
```

```bash
uv run convertgame run path/to/game.apk -o workspace/mygame
```

```bash
uv run convertgame scan path/to/game.apk
```

```bash
uv run pytest -q
```

Gói lớp reskin, kiểm tra bản reskin, và gói gọn cho Xưởng asset trên web:

```bash
uv run convertgame layerpack workspace/mygame
uv run convertgame validate-reskin workspace/mygame path/to/reskinned
uv run convertgame workshop-pack workspace/mygame path/to/web-game/src/reskin-pack --game-src path/to/web-game/src
uv run convertgame workshop-import workspace/mygame smashfest-reskin.zip path/to/empty-folder
```

`workshop-pack` chép đúng giá trị gốc sang dạng nhẹ, khoảng 11 MB và 260 tệp. Gói gồm:
- JSON theo từng loại;
- texture webp;
- vùng UV và lưới UV của mỗi texture (gộp mọi vật dùng nó);
- atlas ảnh nhỏ.

Lệnh này cũng khớp tên material trong GLB của game với chất liệu gốc.

`workshop-import` nhận gói `.zip` mà Xưởng asset xuất ra (texture đã sửa cùng mặt nạ pixel đã đổi):
- Ghi vào thư mục đích theo bố cục layer pack, mỗi bản sao texture một file. Pixel không sửa lấy lại nguyên từ PNG gốc.
- Thêm `unity/`: mỗi texture một file, kèm GUID.
- Đọc `vfx-edits.json` (sửa hiệu ứng hạt) nếu có:
  - Mỗi màu đổi được ghi đúng đường dẫn của nó trong `vfx/<hiệu ứng>/vfx.json`, cập nhật cả `colours[]`. Màu không còn khớp giá trị gốc (gói xuất từ bản khác) thì bỏ qua và báo.
  - Hệ số cỡ hạt nhân `startSize`/`startSizeY`/`startSizeZ` (giá trị, min, max, multiplier). Nhịp, phát hạt, shape giữ nguyên.
  - Ảnh hạt vẽ lại và bản đổi màu riêng cho từng hiệu ứng được chép vào `unity/vfx/`, kèm `README.txt` nói thay file nào.
  - Ảnh hạt vẽ lại mà cũng là sprite 2D trong `2d/sprites.json` thì ghi thêm vào `2d/sprites/` để `validate-reskin` so với bản gốc; `README.txt` ghi GUID và atlas.
- Đọc `ui-edits.json` (sprite UI vẽ lại/đổi màu) nếu có:
  - Mỗi sprite ghi vào `2d/sprites/<tên>.png` theo `2d/sprites.json` để `validate-reskin` kiểm tra cỡ, pixel đổi, 9-slice, atlas. Sprite không có trong gói gốc hoặc đường dẫn ảnh lạ thì báo lỗi, không ghi.
  - Chép thêm vào `unity/ui/`, kèm `README.txt`: GUID, cỡ, atlas và rect khi sprite cắt từ atlas, border khi là 9-slice.
- Đọc `scene-edits.json` (ánh sáng cảnh) nếu có:
  - Chỉ đổi giá trị được sửa trong `lighting.json`: màu đèn (tắt nhiệt độ màu để màu hiện đúng), cường độ × hệ số (0,1–5), xoay ngang (−180…180°, tính lại quaternion theo thứ tự Unity Z, X, Y), cường độ ánh sáng môi trường. Camera, loại đèn, bóng đổ, sương mù giữ nguyên.
  - Cảnh/đèn không có trong gói gốc hoặc giá trị ngoài khoảng thì báo lỗi và giữ nguyên.
  - `unity/scene/README.txt` ghi trước → sau cần đặt trong Inspector (Color, Intensity, Rotation) và Lighting window (Intensity Multiplier).
- Đọc `smashfest-looks.json` (chất liệu đã sửa) nếu có:
  - Ghi lại mọi `layers.json` (vật thể và `rigs/`) có chất liệu đó: giá trị, keyword, lớp bật/tắt. Lựa chọn gắn keyword kéo theo keyword của nó.
  - Thuộc tính lạ, sai kiểu, ngoài khoảng, lựa chọn không có, chất liệu không có thì báo lỗi và giữ nguyên.
  - `unity/materials/<tên>.mat`: `.mat` gốc (từ `unity_project/` hoặc `output/unity/data/` cạnh layer pack) chỉ đổi đúng các giá trị và keyword đó; `README.txt` ghi trước → sau.
- Chạy `validate-reskin` và ghi `report.md` (gồm cả dòng kiểm tra cỡ hạt, màu bỏ qua, sprite UI, ánh sáng cảnh, chất liệu).

Với texture dùng chung, `validate-reskin` coi vùng UV là hợp của mọi vật dùng texture đó.

Công cụ ảnh cho AI (máy chủ MCP SmashFest Assets của game web gọi qua dòng lệnh, in ra đúng một JSON):

```bash
uv run python -m convertgame.workshop_tools kit   --workshop path/to/web-game/src/reskin-pack --layerpack workspace/mygame/layerpack --texture apricot_1x1.png --wish "sọc kẹo" --out path/to/kit
uv run python -m convertgame.workshop_tools check --workshop path/to/web-game/src/reskin-pack --layerpack workspace/mygame/layerpack --texture apricot_1x1.png --image new.png --save fitted.png
```

- `kit` ghi bộ ảnh vẽ lại giống nút tải bộ ảnh của Xưởng: texture gốc, vùng UV, lưới UV màu hồng, ảnh mô hình
  (cần `--layerpack`) và `loi-nhan.txt`. Ảnh dữ liệu (mặt nạ/normal) bị từ chối.
- `check` chạy đúng các bước kiểm tra như khi thả ảnh vào Xưởng:
  - sai tỉ lệ ❌;
  - co giãn về cỡ gốc;
  - phần ngoài vùng UV và alpha lấy lại từ gốc (`--whole-image` / `--new-alpha` để bỏ);
  - ảnh giống hệt gốc;
  - độ khớp lưới UV;
  - ảnh dùng chung.

  `--save` ghi ảnh đã khớp để thả vào Xưởng.
- Chỉ đọc gói, không ghi vào game.

## Chạy trên Modal

1. Lưu token Modal vào máy (tự chạy lệnh mà trang Modal hiển thị, không dán token vào file trong repo):

```bash
uv run modal token set --token-id <ak-...> --token-secret <as-...> --profile anhngocforwork2604
```

```bash
uv run modal profile activate anhngocforwork2604
```

2. Chạy một lần (upload APK lên Volume, xử lý trên cloud, tải zip kết quả về `./workspace`):

```bash
uv run modal run modal_app.py --apk path/to/game.apk
```

3. Hoặc deploy thành API riêng (có proxy auth):

```bash
uv run modal deploy modal_app.py
```

Gọi API bằng proxy token (`wk-...` / `ws-...`), đặt trong biến môi trường, không ghi vào code:

```bash
curl -H "Modal-Key: $MODAL_KEY" -H "Modal-Secret: $MODAL_SECRET" -F "file=@game.apk" https://<workspace>--convertgame-web.modal.run/jobs
```

| Endpoint | Ý nghĩa |
|---|---|
| `POST /jobs` | upload (field `file`) → `job_id` |
| `GET /jobs/{id}` | trạng thái, thống kê, log |
| `GET /jobs/{id}/download` | zip kết quả |
| `GET /jobs/{id}/view/report.html` | báo cáo HTML |
