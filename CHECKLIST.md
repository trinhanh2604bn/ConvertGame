# ConvertGame: checklist việc tiếp theo

Cập nhật: 2026-11-10. Kế hoạch tổng ở [PLAN.md](PLAN.md), cách dùng ở [README.md](README.md).

## ✅ Đã xong

- [x] Lõi pipeline: nạp APK/XAPK/OBB → nhận diện engine → tách asset → manifest → báo cáo
- [x] Unity: UnityPy (texture, sprite, audio, mesh, font, text) + AssetRipper 2.0 (project Unity có scene, prefab, animation)
- [x] Giao diện web `convertgame ui` + GamePack zip có sẵn cấu trúc để làm game
- [x] Việc 1, asset dùng được ngay: audio OGG, sửa nhãn, AI gắn nhãn (Gemini), sprite cắt đúng khung + pivot/9-slice/`.meta`, GIF animation
- [x] Việc 2, hiểu logic game: Il2CppDumper, code map, game digest (bảng level), AI viết GDD, CodePack, GDD mẫu Kitty Jam
- [x] Việc 3, NodeCanvas: đăng nhập OAuth trong tool, tab 🪄 Ảnh → Asset, tự xoá quầng sáng, nhóm Regenerated
- [x] Đăng nhập NodeCanvas trên máy (token ở `~/.convertgame/`)
- [x] Chạy toàn luồng Ảnh → Asset từ tool (logo `gamename.png` → logo sạch 1437×938, khoảng 5,5 phút)

- [x] 🧺 Nguyên liệu: icon/tên/hướng màn hình/quyền (đọc thẳng từ APK), 21 SDK, quảng cáo/IAP, chữ UI + bảng dịch, bảng màu, VFX, thiết lập project, checklist còn thiếu gì
- [x] Giao diện 3 giai đoạn: trang chủ project → trang project có sidebar + 📋 Overview (sửa luật/thông số, chốt brief) → 🏗️ Build (tiến độ, checklist, đội agent, test)
- [x] Agent Tester + chạy test tự động bằng Unity batchmode
- [x] Chạy thử Play Mode tự động + ảnh chụp màn hình cho reviewer; 5 skill cho Dev/Tester; cố vấn thư viện bên thứ ba còn là khung rỗng
- [x] Chọn nơi lưu project Unity khi chốt, nút Mở bằng Unity, tạm dừng êm khi agent hết lượt
- [x] Tách màn hình tham chiếu từ video (AI mô tả bố cục), đo nguyên liệu đã dùng lúc chạy thử, chấm % giống bản gốc
- [x] Skill faithful-clone + complete-game-qa, độ giống game gốc (6 phần), bot/kịch bản QA, build bản chơi thử Windows/Android, xin asset thiếu qua NodeCanvas
- [x] Tích hợp Claude-Code-Game-Studios (skill game-specialists: 13 chuyên gia + rule), quay lại bước nguyên liệu khi thiếu thông tin (request_ingredient)
- [x] Skill studio-protocol: tin nhắn thân thiện + khối TASK/RESULT/FIX, done_when kiểm chứng được, blocking/judgement, thử lại phiên mới, bài học
- [x] 🏗️ Build game: ChatGPT (PM/review) + Claude Code (dev) + bạn duyệt quyết định, chat chung, MCP server chung, git commit mỗi task, Unity tự compile
- [x] Rule & Feel: hồ sơ game feel đo từ dữ liệu, đường cong độ khó, Rule spec (AI), phân tích video gameplay (ffmpeg + AI)

## 🔎 Cần bạn kiểm tra (mình không làm thay được)

- [ ] **Đổi token Modal** đã lộ trong ảnh chụp (proxy token `wk-…/ws-…`), rồi lưu token mới bằng `modal token set`
- [ ] Mở `workspace/kittyjam/unity_project/ExportedProject` bằng **Unity 2022.3.50f1** và ghi lại lỗi (material hồng, lỗi compile)
- [ ] Kéo `GamePack/Sprites` vào một project Unity, xem viền 9-slice / pivot có đúng không (file `.meta`)
- [ ] Bấm **🤖 AI nghe & gắn nhãn audio** (server của bạn đã có `GEMINI_API_KEY`) và nghe lại vài file
- [ ] Bấm **✨/💎 Viết GDD** bằng AI, so với GDD mẫu `workspace/kittyjam/gdd.md`
- [ ] Chơi thử Kitty Jam gốc để trả lời các câu hỏi ở mục 9 của GDD (luật thua, `Moves`, mèo tự nhảy sang lồng mới…)
- [ ] Chạy lại server của bạn để có bản mới: tắt `convertgame ui` cũ → `uv sync --extra dev --extra ai --extra nodecanvas` → `uv run convertgame ui`
- [ ] Kitty Jam: tìm lại font **Lilita One** (Google Fonts, giấy phép OFL) và **Simply Rounded Bold**: game chỉ có atlas SDF, không có file TTF
- [ ] Lấy từ Google Play Console: product id + giá IAP, ảnh/mô tả store listing, danh sách sự kiện analytics chính xác (tool chỉ đoán được tên ứng viên từ code)
- [ ] Tab 🏗️ Build game: duyệt kế hoạch ChatGPT đề xuất cho Kitty Jam rồi để studio chạy vài task, xem chất lượng code / review
- [ ] Cài bản thật cho thư viện đang là khung rỗng (ít nhất **DOTween**, miễn phí): không có nó mọi tween trong game không chạy. Odin/Spine cần license của công ty
- [ ] Cài **Android Build Support** (kèm OpenJDK, Android SDK & NDK) cho Unity 2022.3.50f1 trong Unity Hub để build APK
- [ ] Duyệt thay các thư viện mã nguồn mở bị nhúng còn rỗng (SimpleJSON, JSONObject, SoftMask) bằng bản thật thay vì viết lại tay
- [ ] Cho mình biết các game khác của công ty dùng engine gì (để xếp thứ tự việc 5)
- [ ] Bấm **📐 Rule spec** và **🎬 Phân tích video** (cần `GEMINI_API_KEY` hoặc `ANTHROPIC_API_KEY`); quay 1–2 phút gameplay Kitty Jam để thử

## 🛠️ Việc tiếp theo cho tool (đề xuất theo thứ tự)

### Việc 4: Unity project mở sạch lỗi ✅ (đã thử trên Unity 6000.6; chưa thử trên 2022.3.50f1)
- [x] Bỏ DLL khung rỗng của package, thêm package thật đúng phiên bản (`Packages/manifest.json`)
- [x] Trỏ lại tham chiếu script (MD4 fileID) và shader theo tên, import TMP Essential Resources, đặt URP asset
- [x] Script game biên dịch được: 648 script, 0 lỗi (Unity 6000.6)
- [x] Xuất dữ liệu 32 level ra JSON (`output/levels/`, GamePack `Data/Levels/`)
- [ ] Bạn mở project bằng Unity 2022.3.50f1 (cài qua Unity Hub) để xác nhận
- [ ] Thay DLL bên thứ ba còn là khung rỗng (DOTween, Odin, Spine, NiceVibrations, UnityUIExtensions) bằng bản thật
- [ ] 33 script debug của URP (`DebugUIHandler*`) chưa trỏ lại được: chỉ dùng trong prefab debug, có thể xoá các prefab đó

### Việc 5: thêm engine
- [ ] Cocos Creator / Cocos2d-x: tìm key XXTEA, giải mã `.jsc`/`.luac`, map UUID ra tên file
- [ ] Godot: GDRE Tools (khôi phục project + GDScript)
- [ ] Unreal: FModel/CUE4Parse, tìm AES key, xuất mesh/texture/audio
- [ ] GameMaker: UndertaleModTool CLI

### Việc 6: NodeCanvas nâng cao
- [ ] Dựng 3D từ ảnh: `run_model3d_node` → GLB, xem trước 3D trong giao diện
- [ ] Chạy hàng loạt nhiều ảnh chụp màn hình; chọn từng asset để vẽ lại; chạy lại asset lỗi
- [ ] Node Game Logic từ ảnh chụp màn hình để AI hiểu luật chơi, đưa kết quả vào GDD
- [x] Bảng màu (palette) của game, đưa vào GamePack (`Kit/palette.png`)

### Việc 6b: Build thông minh hơn
- [x] Kết nối Unity Editor đang mở (bridge riêng): compile, test, chạy thử ngay trong Editor; Dev/Tester có tool `unity_check`
- [x] Chạy thử có thao tác: kịch bản `Task<id>Scenario.json` (tap, expect, chụp ảnh từng bước)
- [x] Gửi khung hình game gốc (từ video gameplay) cho reviewer để so với ảnh chạy thử
- [ ] Chấm điểm độ giống tự động theo từng màn hình
- [ ] Tự cài thư viện mã nguồn mở qua OpenUPM sau khi producer đồng ý

### Việc 7: nguồn asset khó
- [ ] Bundle / `global-metadata.dat` bị mã hoá: plugin giải mã theo từng game; dump lúc chạy bằng Frida trên máy test
- [ ] Asset tải từ server (Addressables remote, Play Asset Delivery): kéo cache từ máy qua `adb pull`
- [ ] Video gameplay: tách frame bằng ffmpeg + tách voice/nhạc/SFX bằng Demucs
- [ ] Xem trước Spine / Live2D và model 3D (three.js) ngay trong giao diện

### Việc 8: vận hành và chia sẻ cho team
- [ ] Nút xoá/dọn lần tách, hiện dung lượng workspace
- [ ] Đưa giao diện lên Modal để cả team dùng qua link (cần token Modal mới; callback OAuth NodeCanvas theo URL Modal)
- [ ] `git init` + commit + CI chạy test
- [ ] Hướng dẫn ngắn cho team (quy trình: APK → GamePack → Unity)
