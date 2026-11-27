# Bộ skill ConvertGame — nghiên cứu và cách duy trì

Đối chiếu ngày 10/11/2026. Bộ này phục vụ hai môi trường khác nhau:
tool Python/FastAPI ConvertGame và project Unity được Studio tạo để viết lại game.
Nội dung là hướng dẫn riêng cho repo, không phải chứng nhận của Anthropic/OpenAI/Unity.

## Cơ sở thiết kế

| Nguồn chính thức đã đọc | Áp dụng vào repo |
| --- | --- |
| [Agent Skills specification](https://agentskills.io/specification) | Mỗi skill là thư mục có SKILL.md; YAML name/description; tên trùng thư mục; tài nguyên dùng đường dẫn tương đối |
| [Claude Code skills](https://code.claude.com/docs/en/skills) | Cài project skill vào .claude/skills/; mô tả giúp chọn skill; đọc nội dung khi dùng; không dùng frontmatter đặc thù Claude trong bộ dùng chung |
| [Anthropic authoring practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) | Hướng dẫn ngắn, điều kiện kích hoạt rõ, tách reference khi cần, kiểm tra trên tình huống thực tế |
| [OpenAI skill guidance](https://learn.chatgpt.com/docs/build-skills) | Cài thêm bản vào .agents/skills/ để Codex khám phá tự nhiên; skill là hướng dẫn và tài nguyên, không thay quyền sandbox |
| [Unity serialization 2022.3](https://docs.unity3d.com/2022.3/Documentation/Manual/script-Serialization.html) | Giữ hợp đồng field serialized; đọc dữ liệu prefab và kiểu thực tế trước khi đổi logic |
| [Unity asset metadata](https://docs.unity3d.com/2022.3/Documentation/Manual/AssetMetadata.html) | Giữ .meta/GUID và liên kết asset; tránh tái tạo metadata để che lỗi tham chiếu |
| [Unity lifecycle 2022.3](https://docs.unity3d.com/2022.3/Documentation/Manual/ExecutionOrder.html) | Không giả định thứ tự Awake giữa mọi object; phân biệt scene-loaded với runtime instantiation |

Các URL Unity là mốc 2022.3 của game đã khảo sát; khi dùng API cụ thể phải đọc ProjectVersion.txt
của project hiện tại. Quy tắc vai trò, MCP và harness bên dưới được rút từ source repo, không gán cho Unity.

## Bằng chứng trong repo và điểm đã sửa

- studio.py: Codex PM chạy read-only; Codex coding chạy workspace-write trong phiên riêng.
  Vai trò Dev/Tester được giữ nguyên qua fallback. Skill bàn giao quy định Dev phải triển khai và
  không hỏi lại quyền code chỉ vì Claude hết quota.
- studio_mcp.py: game_context có truy vấn giới hạn theo class/level/từ khóa. Một số yêu cầu toàn bộ
  tài liệu bị chuyển sang đọc lát cắt; skill dùng đúng topic thay vì bắt agent tìm file lớn không tồn tại.
- brief.py và studio.py: context_pack.md là điểm bắt đầu; brief producer được ưu tiên cho ý định sản phẩm.
  Tên hàm/RVA và đề xuất GDD không đủ chứng minh luật gốc.
- StudioTestHarness.cs: test là hàm static không tham số, được gọi đồng bộ. Không có cơ chế await Task
  hay chạy IEnumerator. Đã bỏ hướng dẫn quay vòng coroutine dựa vào thời gian chưa tiến.
- StudioPlaySmoke.cs: chỉ hỗ trợ wait/shot/tap/tap_at/expect/expect_text. Tap có thể báo dispatch thành công
  dù OnMouse không có handler. Skill yêu cầu quan sát kết quả, không coi tap hoặc ảnh splash là gameplay đạt.
- unity_run.py: có live Editor/batch mode, có trường hợp bỏ qua kiểm tra hoặc dùng scenario cũ.
  Skill yêu cầu phân biệt chưa chạy, không có test, compile sạch và tiêu chí gameplay thực sự được kiểm.
- playbooks cũ: đã bỏ mặc định 60 FPS, giả lập ads thành công, suy luật từ tên hàm và dùng easing cố định
  như thể là số đo gốc. Giữ lựa chọn có bằng chứng và phân biệt ước lượng với dữ liệu đo.

## Danh mục và nơi chỉnh sửa

| Skill | Nguồn được duy trì | Dùng khi |
| --- | --- | --- |
| convertgame-maintenance | .claude/skills/convertgame-maintenance/ | Sửa tool Python, API, UI, pipeline và Studio |
| studio-task-workflow | convertgame/playbooks/studio-task-workflow/ | Bắt đầu task, handoff, phân vai, đánh giá bằng chứng |
| unity-il2cpp-restore | convertgame/playbooks/unity-il2cpp-restore/ | Viết lại logic stub, bảo toàn serialized contract |
| mobile-puzzle-architecture | convertgame/playbooks/mobile-puzzle-architecture/ | Kết nối luật board/container, state, restart/save |
| game-feel-juice | convertgame/playbooks/game-feel-juice/ | Tái tạo timing, curve, animation, audio/VFX/haptics |
| unity-runtime-debug | convertgame/playbooks/unity-runtime-debug/ | Điều tra compile/runtime, loading kẹt, ảnh sai |
| unity-editor-tests | convertgame/playbooks/unity-editor-tests/ | Viết test hành vi và scenario đúng harness |

Hai skill có reference chuyên biệt: studio-task-workflow/references/studio-contract.md và
unity-editor-tests/references/harness.md. Maintenance có references/repo-map.md.
Không bắt agent đọc tất cả reference mỗi lần.

Studio cài sáu game skill vào cả .claude/skills/ và .agents/skills/ của project build.
Các gói bổ sung trong skills/<name>/ được copy sau playbooks và có thể ghi đè file trùng tên;
chỉ thêm gói đã kiểm tra. Các file riêng có sẵn trong thư mục đích được giữ nguyên.
Tool repo có CLAUDE.md/AGENTS.md trỏ đến maintenance skill, tránh trộn với vai trò trong game.

## Kiểm tra và giới hạn

Chạy từ root:

~~~powershell
.venv/Scripts/python.exe scripts/validate_skills.py
.venv/Scripts/python.exe -m pytest tests/test_studio.py -q -p no:cacheprovider --basetemp workspace/_skills_check_new
~~~

Dùng thư mục basetemp mới; pytest có thể xóa nội dung thư mục nó quản lý.
Validator kiểm tra frontmatter portable, tên, nội dung và reference nội bộ. Có thể truyền thêm root skill
đã cài để kiểm tra bản trong project build. Validator không chứng minh agent sẽ luôn tuân thủ nội dung.
Test Studio kiểm tra từng file nguồn/reference được cài giống nhau cho cả hai provider và các luồng quota/vai trò.
Các quick_validate.py của skill-creator cũng được chạy trên từng skill nguồn.

Các tình huống rà soát hành vi: Codex Dev thay Claude được triển khai; PM giữ read-only; Tester giữ phạm vi;
stub tween không chặn vô hạn; zero test không bị coi là gameplay đạt; tap dispatch không chứng minh action xảy ra;
signature không bị coi là luật gốc; frame-based test được chuyển sang scenario.
Đây là kiểm tra nội dung và integration bằng fixture, chưa phải đánh giá agent live hay test game Unity trên thiết bị.
Khi có log lỗi thực tế mới, bổ sung case hồi quy có mục tiêu thay vì tích lũy lệnh cấm chung vào mọi skill.

## Bổ sung phối hợp kỹ thuật

Theo yêu cầu producer, Studio có MCP propose_solution để bàn giao vấn đề/bằng chứng/giải pháp/kiểm chứng
giữa các vai. Đây là phối hợp tuần tự, không khởi chạy thêm agent song song. PM nhận đề xuất của mọi vai;
Dev/Tester nhận đề xuất đúng người hoặc gửi toàn đội trong task hiện tại.
Review chưa duyệt được chuyển thẳng thành việc sửa; sau số vòng sửa cấu hình, PM có thể đổi cách làm
trong phạm vi đã duyệt. Mặc định giới hạn 2 đợt đổi phương án rồi tạm dừng có báo cáo.
Ngân sách/quota, sandbox, quyền sửa của từng vai và quyết định producer vẫn có hiệu lực.
Thay đổi kỹ thuật thông thường không phải lý do hỏi producer; thay đổi sản phẩm/chi phí/quyền cao hơn vẫn cần hỏi.
