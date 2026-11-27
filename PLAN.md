# ConvertGame: kế hoạch xây tool tách tài nguyên game từ APK

> Mục tiêu: đưa vào 1 file APK/XAPK/APKS (+OBB), tool tự **nhận diện engine**, **tách toàn bộ tài nguyên** (ảnh 2D, sprite, atlas, model 3D, animation, audio, voice, SFX, BGM, font, shader, scene/prefab, config, code đã decompile), **chuẩn hoá** sang định dạng mở, **phân loại bằng AI**, và xuất ra một **project dựng lại được** (ưu tiên Unity, vì phần lớn game mobile làm bằng Unity).

> ⚖️ Phạm vi hợp pháp: chỉ dùng cho game mình **có quyền** (game của studio mình bị mất source, game đã mua license, mod/nghiên cứu/bảo tồn được phép). Asset và code của game bên thứ ba thuộc bản quyền của họ. Tool hỗ trợ khôi phục/port/phân tích, không dùng để đóng gói lại hay phát hành bản sao game của người khác.

---

## 1. Sơ lược các nguồn đã cho

| Tool | Làm được gì | Vai trò trong pipeline | Hạn chế |
|---|---|---|---|
| **JADX** (skylot/jadx) | Decompile DEX → Java/Kotlin, giải mã `AndroidManifest.xml`, `resources.arsc`, có CLI (`jadx -d out app.apk`) | Phần Android: Activity, SDK quảng cáo/IAP, key mã hoá bị hardcode trong Java, cấu hình | Không đụng tới logic game trong `.so` hay asset Unity |
| **Il2CppDumper** (Perfare) | Từ `libil2cpp.so` + `global-metadata.dat` → `dump.cs`, DLL rỗng (chỉ có chữ ký), `script.json` để nạp vào IDA/Ghidra | Khôi phục **tên class/method/field** cho game Unity IL2CPP, để AssetRipper/UnityPy đọc đúng MonoBehaviour | Thân hàm rỗng; metadata bị mã hoá/sửa header thì phải gỡ trước |
| **Cpp2IL** (SamboyCoding) | Giống Il2CppDumper nhưng sinh DLL có **IL tái dựng một phần**, có CLI và plugin | Bổ sung/thay Il2CppDumper; đưa DLL vào AssetRipper để ra script stub đúng | IL chưa hoàn chỉnh, logic phức tạp vẫn phải viết lại |
| **AssetStudio** (Perfare, bản fork Razviar/aelurum) | Duyệt và export Texture2D, Sprite, AudioClip, Mesh, Animator, Font, TextAsset từ bundle Unity; fork **AssetStudioModCLI** chạy được không cần GUI | Export **hàng loạt** nhanh theo loại asset | Không dựng lại scene/prefab; bản gốc đã ngừng phát triển |
| **UABEA** (nesrak1) | Mở/sửa/ghi lại AssetBundle, xem raw field, plugin texture/text | Điều tra thủ công, sửa bundle, xem cấu trúc khi tool tự động lỗi | Chủ yếu là GUI, khó tự động hoá. Dùng **UnityPy** (Python) cho phần tự động |
| **AssetRipper** | Chuyển toàn bộ file Unity (APK, bundle, Addressables) thành **project Unity mở được**: scene, prefab, material, animation, mesh (FBX/glTF), audio, script stub | **Lõi tái dựng** cho game Unity | Shader chỉ ra bản dummy/decompile một phần; script không có logic |
| **NodeCanvas** (node-canvas.replit.app) | Công cụ nội bộ dạng node-graph: phân tích screenshot game, tách asset, vẽ lại sạch bằng AI, sinh palette, dựng 3D (Tripo/Agent). MCP server `https://node-canvas.replit.app/mcp` (HTTP, OAuth), 49 tool (xem mục 7b.1) | **Hub của nhánh B** (mục 7b): ảnh chụp → asset; đồng thời là mẫu **UI dạng node-graph** cho pipeline | Gen ảnh tốn quota provider (hiện chỉ ChatGPT/Codex đã kết nối, Gemini chưa); build asset sheet mất vài phút |

**Tool cần bổ sung** (các nguồn trên chưa có): `apktool`, **UnityPy**, **vgmstream** (FSB/Wwise/ADX/HCA…), **ffmpeg**, **Blender headless** (FBX → glTF), **FModel/UEViewer/repak** (Unreal), **gdsdecomp/GDRE Tools** (Godot), **UndertaleModTool** (GameMaker), **Ghidra** (phân tích `.so`), **Whisper** (nhận dạng giọng nói).

### 1.1 Repo bổ sung sau khi research (cập nhật 2026-11)

| Nhóm | Repo | Dùng để | Ghi chú |
|---|---|---|---|
| Unity lõi (Python) | [UnityPy](https://github.com/UnityPy-Org) | Thư viện Python đọc/ghi/xuất asset Unity, hỗ trợ Unity 3.0+ (`pip install unitypy`) | **Lõi tự động hoá** thay cho UABEA/AssetStudio GUI |
| Unity CLI | AssetStudioModCLI (fork AssetStudio của aelurum) | Export hàng loạt qua dòng lệnh, có Live2D cubism export | Chưa xác minh trạng thái 2026, kiểm tra lại trước khi pin |
| IL2CPP | [Il2CppInspectorRedux](https://github.com/LukeFZ/Il2CppInspectorRedux) | Fork còn bảo trì của Il2CppInspector (bản gốc đã dừng), sinh header C++, script cho IDA/Ghidra, project C# | Dùng song song với Cpp2IL/Il2CppDumper để đối chiếu |
| IL2CPP | Cpp2IL (bản `development`) | DLL có IL tái dựng | Đã có ở mục 1 |
| IL2CPP lúc chạy | frida-il2cpp-bridge, Zygisk-Il2CppDumper | Dump metadata khi `global-metadata.dat` bị mã hoá (đọc từ bộ nhớ trên máy test) | Chỉ dùng cho game của công ty |
| Mono | ilspycmd (ICSharpCode/ILSpy) | Decompile `Assembly-CSharp.dll` ra C# | |
| Cocos | [JSC-PyDecrypt-Tool](https://www.github.com/bartlomiejduda/JSC-PyDecrypt-Tool), Mas0nShi/jsc-Decryption, zboralski/reverse | Giải mã `.jsc` (XXTEA + gzip); zboralski/reverse tìm key XXTEA tĩnh trong `.so` ARM64 | `.jsc` dạng bytecode SpiderMonkey thì chưa có decompiler tốt |
| Godot | GDRE Tools (bruvzg/gdsdecomp) | Khôi phục project Godot + GDScript | |
| Unreal | FModel / CUE4Parse, repak | Đọc `.pak`/IoStore, export mesh/anim/texture/audio | Cần AES key |
| Audio | vgmstream, ww2ogg + revorb, Demucs/UVR | Giải mã Wwise/FMOD/CRI; **Demucs** tách voice/BGM/SFX từ video gameplay (nhánh B) | |
| 2D anim | Spine runtimes/Skeleton Viewer, Live2D Cubism Viewer | Kiểm tra và render preview animation đã tách | Phải đúng version runtime |
| Tách nền/segment | [BiRefNet](https://github.com/ZhengPeng7/BiRefNet) (+ biến thể ToonOut cho anime), SAM 2, [ComfyUI-RMBG](https://github.com/1038lab/ComfyUI-RMBG) | Cắt nhân vật/vật thể khỏi screenshot (nhánh B) | BiRefNet cho tách tự động, SAM 2 cho chỉnh theo điểm/box |
| Ảnh → 3D | TRELLIS / TRELLIS.2 (Microsoft, MIT), TripoSR (MIT), Hunyuan3D 2.1 | Dựng mesh + texture từ ảnh chụp (nhánh B) | TRELLIS.2 cần khoảng 16–24 GB VRAM; Hunyuan3D có giới hạn license, bản 3.x không mở |
| Sprite → rig | Nghiên cứu SpriteToMesh (arXiv 2602.21153) | Tự sinh mesh cho skeletal animation 2D từ sprite | Mới ở mức paper |

---

## 2. Thực tế: lấy được gì, không lấy được gì

| Loại | Mức khôi phục | Ghi chú |
|---|---|---|
| Texture, sprite, atlas, UI | ~100% | Cắt sprite theo rect trong atlas, ghép lại 9-slice |
| Audio (BGM/SFX/voice) | ~100% | Unity FSB5, Wwise `.bnk/.wem`, FMOD `.bank`, CRI `.acb/.awb` (có thể cần key) |
| Mesh 3D, skeleton, skin | 90–100% | Xuất glTF/FBX |
| Animation (AnimationClip, Spine, Live2D, DragonBones) | 80–100% | Spine/Live2D giữ nguyên file gốc là dùng lại được, cần đúng phiên bản runtime |
| Scene, prefab, layout UI | Unity: tốt (AssetRipper). Engine khác: thấp | |
| Config/bảng dữ liệu (JSON, protobuf, FlatBuffers, ScriptableObject) | Cao | Protobuf cần suy ra schema từ code đã dump |
| Shader | Thấp–trung bình | Thường phải viết lại (AI hỗ trợ được) |
| **Logic game (code)** | **Thấp** | IL2CPP/native chỉ ra chữ ký + mã máy. Mono (`Assembly-CSharp.dll`) thì decompile gần đủ bằng ILSpy |
| Nội dung tải về lúc chạy (CDN, Addressables remote, Play Asset Delivery) | Không có trong APK | Cần lấy từ cache trên máy (`/sdcard/Android/data/<pkg>/`) hoặc file split/OBB |
| Logic phía server | Không thể | Game online phải viết lại backend |

→ "Tái tạo hoàn chỉnh" nghĩa là: **asset đầy đủ + cấu trúc scene/prefab + bản đồ code (tên class/method) + tài liệu thiết kế do AI suy luận**. Logic gameplay vẫn cần dev viết lại, có AI hỗ trợ.

---

## 3. Kiến trúc tổng thể

```
           ┌──────────────┐
 APK/XAPK  │ 1. Ingest    │  giải nén, gộp split APK + OBB, hash, tạo workspace
 ─────────▶│              │
           └──────┬───────┘
                  ▼
           ┌──────────────┐
           │ 2. Fingerprint│  nhận diện engine + phiên bản + mã hoá
           └──────┬───────┘
                  ▼
   ┌──────────────┼────────────────┬─────────────┬────────────┐
   ▼              ▼                ▼             ▼            ▼
 Unity        Unreal           Cocos2d-x/     Godot      GameMaker / Defold /
 (Mono/IL2CPP) (.pak/.utoc)    Creator (JS)   (.pck)     Flutter / native
   │              │                │             │            │
   └──────────────┴───────┬────────┴─────────────┴────────────┘
                          ▼
           ┌──────────────────────────┐
           │ 4. Normalize/Convert     │ PNG, WAV/OGG, glTF, Spine JSON, JSON data
           └──────────┬───────────────┘
                      ▼
           ┌──────────────────────────┐
           │ 5. AI Enrich             │ phân loại, gắn tag, transcript, tóm tắt code, GDD
           └──────────┬───────────────┘
                      ▼
           ┌──────────────────────────┐
           │ 6. Rebuild & Report      │ project Unity/Godot, manifest.json, báo cáo HTML
           └──────────────────────────┘
```

### Stack đề xuất
- **Orchestrator:** Python 3.11+ (UnityPy, tốt cho xử lý nhị phân, dễ gọi các tool khác), CLI bằng `typer`.
- **Tool ngoài** chạy qua `subprocess` theo một interface chung `Extractor` (input path → output dir + log + manifest con).
- **Hàng đợi job:** tuần tự là đủ cho MVP; sau này dùng `asyncio` hoặc Celery/RQ nếu xử lý hàng loạt.
- **UI:** giai đoạn sau. Web UI (FastAPI + React) dạng node-graph như ý tưởng NodeCanvas: kéo APK vào, xem cây asset, nghe audio, xem trước sprite/model (three.js), animation Spine (spine-player).
- **AI:** lớp `LLMProvider` trừu tượng (Gemini / Claude / OpenAI / Ollama local), đổi qua config.
- **MCP server:** cung cấp tool cho Claude Code/Claude Desktop điều khiển pipeline (mục 6).

### Cấu trúc thư mục
```
ConvertGame/
  convertgame/
    cli.py
    ingest/            # apk, xapk, apks, apkm, obb
    fingerprint/       # rules engine detection
    extractors/
      unity/           # unitypy, assetripper, il2cpp (cpp2il/il2cppdumper), audio
      unreal/
      cocos/
      godot/
      gamemaker/
      android/         # jadx, apktool
    converters/        # texture, audio, model, animation, data
    ai/
      providers/       # gemini.py, claude.py, openai.py, ollama.py
      tasks/           # classify_audio, tag_sprite, transcribe, summarize_code, gdd
    rebuild/           # unity_project, godot_project
    report/            # manifest + html report
    mcp_server.py
  tools/               # binary bên thứ ba (tải qua script setup, không commit)
  workspace/<game_id>/ # output theo từng game
```

---

## 4. Chi tiết từng bước

### 4.1 Ingest
- Hỗ trợ `.apk`, `.xapk`/`.apkm`/`.apks` (zip chứa nhiều split APK + OBB), OBB riêng, thư mục cache kéo từ máy qua `adb pull`.
- Gộp `base.apk` + `split_config.*.apk` + asset pack (Play Asset Delivery) vào một cây file ảo.
- Ghi `ingest.json`: package name, versionCode, ABI, SHA256 từng file.

### 4.2 Fingerprint (nhận diện engine)
Rule dựa trên đường dẫn và magic bytes:

| Dấu hiệu | Engine |
|---|---|
| `lib/*/libil2cpp.so` + `assets/bin/Data/Managed/Metadata/global-metadata.dat` | Unity IL2CPP |
| `assets/bin/Data/Managed/Assembly-CSharp.dll` | Unity Mono |
| `libunity.so`, file có header `UnityFS` / `UnityWeb` | Unity (đọc version từ header) |
| `libUE4.so` / `libUnreal.so`, `*.pak`, `*.utoc/.ucas` | Unreal 4/5 |
| `libcocos2djs.so`, `*.jsc`, `assets/res/import/` | Cocos Creator / Cocos2d-x JS |
| `libcocos2dlua.so`, `*.luac` | Cocos2d-x Lua |
| `*.pck`, `libgodot_android.so` | Godot |
| `assets/game.droid` / `data.win` | GameMaker |
| `libflutter.so` + `flutter_assets/` | Flutter/Flame |
| `game.arcd/.arci` | Defold |
| `libgdx.so` | libGDX |

Đồng thời phát hiện **mã hoá**: entropy cao, header bị sửa (ví dụ bundle không bắt đầu bằng `UnityFS`, metadata không có magic `AF 1B B1 FA`), XXTEA trong Cocos. Ghi lại để bước sau xử lý, hoặc để AI gợi ý hướng gỡ (mục 5).

### 4.3 Extractor theo engine

**Unity (ưu tiên số 1)**
1. **Code:**
   - IL2CPP: `Cpp2IL` → DLL có IL tái dựng; `Il2CppDumper` → `dump.cs`, `script.json`, `stringliteral.json` (để nạp vào Ghidra nếu cần).
   - Mono: copy `Assembly-CSharp.dll` → decompile bằng `ilspycmd` ra `.cs` gần đầy đủ.
2. **Asset:**
   - **AssetRipper** export ra **Unity project** (scene, prefab, material, AnimatorController, AnimationClip, mesh, script stub dùng DLL ở bước 1).
   - Song song, **UnityPy** export phẳng theo loại (dễ xem, dễ AI xử lý): `Texture2D/Sprite → PNG`, `AudioClip → WAV/OGG`, `Mesh → OBJ/glTF`, `TextAsset → bytes/JSON`, `MonoBehaviour → JSON` (dùng typetree hoặc tạo typetree từ DLL bằng `TypeTreeGenerator`).
   - Đọc **Addressables** `catalog.json` để biết bundle nào là remote, tải từ cache máy nếu có.
3. **Audio middleware:** Wwise (`.bnk`, `.wem` → `vgmstream-cli`), FMOD (`.bank` → tách FSB5 → vgmstream), CRI ADX2 (`.acb/.awb` → vgmstream, có thể cần key HCA, thường tìm được trong code).
4. **Animation 2D:** phát hiện Spine (`.skel`/`.json` + `.atlas`, đọc version trong header), Live2D (`.moc3`, `.motion3.json`), DragonBones. Giữ file gốc và tạo preview GIF/MP4.

**Unreal:** `repak`/`FModel` (CLI qua CUE4Parse) để giải nén `.pak`/IoStore. Cần **AES key**: tìm bằng cách quét `.so` (công cụ kiểu AESDumpster). Export mesh/anim sang glTF/psk, texture PNG, audio từ `.uasset` (Wwise thường đi kèm).

**Cocos:** tìm XXTEA key trong `libcocos2djs.so` (chuỗi gần `xxtea`/`jsb_set_xxtea_key`) → giải mã `.jsc` → JS gốc (thường đọc được gần đầy đủ, nhiều khi khôi phục được cả logic). Asset trong `res/` thường là PNG/plist/JSON/MP3 thường. Cocos Creator: map UUID trong `config.json` sang tên file gốc.

**Godot:** `gdsdecomp` (GDRE Tools) khôi phục project gần đầy đủ, gồm cả GDScript.

**GameMaker:** UndertaleModTool CLI: sprite, sound, room, code GML.

**Android chung (mọi engine):** `jadx` decompile Java + `apktool` cho resource/manifest. Quét key, URL CDN, SDK.

### 4.4 Normalize/Convert
- Texture: giải ASTC/ETC2/PVRTC (UnityPy đã hỗ trợ, hoặc `texture2ddecoder`) → PNG; cắt atlas thành sprite riêng; khôi phục alpha tách kênh (`_Alpha` texture).
- Audio: chuẩn hoá ra **WAV (master)** + **OGG (preview)**, loudness và metadata.
- 3D: FBX → **glTF 2.0** qua Blender headless (`blender -b -P convert.py`). Kiểm tra skin, blendshape.
- Animation: AnimationClip → FBX kèm model; Spine giữ nguyên + render preview.
- Data: protobuf/FlatBuffers → JSON (schema suy ra từ class đã dump, AI hỗ trợ dựng `.proto`).

### 4.5 Manifest
`workspace/<game>/manifest.json`, mỗi asset một bản ghi:
```json
{ "id": "a1b2", "type": "audio", "subtype": "voice", "path": "audio/voice/hero_attack_01.wav",
  "source": "sharedassets3.assets#PathID=12345", "duration": 1.82,
  "ai": { "label": "voice", "transcript": "Take this!", "speaker": "hero", "confidence": 0.93 },
  "refs": ["prefab/Hero.prefab"] }
```

---

## 5. Lớp AI: dùng cho việc gì, provider nào

| Tác vụ | Input | Provider gợi ý | Fallback offline |
|---|---|---|---|
| Phân loại audio **voice / SFX / BGM / ambient / UI** | clip ≤ 30s | **Gemini Flash** (nhận audio trực tiếp, có free tier) | Heuristic (thời lượng, loop, tên file) + model CLAP/YAMNet |
| Transcript voice, gán nhân vật | WAV | Gemini audio / Whisper | **Whisper** local (faster-whisper) |
| Đặt tên/gắn tag sprite, gom nhóm theo nhân vật/UI/tile | PNG thumbnail (gom thành lưới để tiết kiệm request) | Gemini Flash vision | Gom nhóm bằng CLIP embedding |
| Đổi tên file vô nghĩa (`tex_0234`) thành tên có ý nghĩa | tag + đường dẫn tham chiếu | Gemini / GPT-mini | rule theo tên GameObject trong prefab |
| Tóm tắt `dump.cs`, vẽ sơ đồ hệ thống, viết lại hàm từ pseudo-code Ghidra | code | **Claude** (ngữ cảnh dài, mạnh về code) | — |
| Gợi ý cách gỡ mã hoá (header lạ, XOR) | hexdump + strings | Claude / GPT | — |
| Sinh **GDD** (game design doc) + kế hoạch port | manifest + tóm tắt code | Claude | — |

Nguyên tắc:
- **Cache theo hash** nội dung, không gọi lại AI cho asset đã xử lý.
- **Rate limiter + batching**, vì free tier Gemini giới hạn số request/phút và /ngày (kiểm tra hạn mức hiện tại trên Google AI Studio). Ưu tiên heuristic và model local trước, chỉ gửi ca khó lên API.
- Mọi output AI có `confidence`; dưới ngưỡng thì đánh dấu `needs_review` để xem lại trên UI.
- Không gửi lên API cloud những asset mà hợp đồng/NDA không cho phép. Có chế độ `--offline` chỉ dùng Ollama/Whisper/CLIP.

---

## 6. Tích hợp Claude qua MCP

Viết `mcp_server.py` (Python MCP SDK) cung cấp các tool:
- `scan_apk(path)` → engine, version, tình trạng mã hoá
- `extract(game_id, stages=[...])` → chạy pipeline
- `list_assets(game_id, type, filter)` / `get_asset(id)` (trả preview)
- `search_code(game_id, query)` trong `dump.cs`/decompiled
- `read_class(game_id, name)`
- `reclassify(asset_id, label)`
- `build_project(game_id, target="unity"|"godot")`

Khi đó, trong Claude Code chỉ cần nói "phân tích game X, gom tất cả voice của nhân vật chính, viết lại class `PlayerController`", Claude tự gọi tool. Gemini/ChatGPT dùng qua lớp provider như mục 5 (hoặc qua function-calling với cùng bộ tool).

---

## 7. Rebuild (tái dựng project)
- **Unity:** dùng project AssetRipper làm gốc → thay script stub bằng DLL từ Cpp2IL (hoặc `.cs` của ILSpy với Mono) → sửa shader (thay bằng URP/Built-in tương đương, AI gợi ý) → mở bằng **đúng phiên bản Unity** (đọc từ header) → scene mở được, asset hiển thị đúng chỗ.
- **Godot / engine khác:** sinh project Godot 4 với asset đã chuẩn hoá (glTF, PNG, OGG, Spine qua plugin), import scene từ dữ liệu layout.
- **Báo cáo HTML:** thống kê asset, danh sách lỗi, gallery, trình nghe audio, bản đồ class.

---

## 7b. Nhánh B: tái tạo asset từ ảnh chụp/video (khi không tách được từ file)

Dùng khi: asset bị mã hoá chưa gỡ được, asset tải từ server, game viết bằng engine không hỗ trợ, hoặc chỉ còn ảnh/video của game cũ. **Hub là NodeCanvas** (công cụ nội bộ gen asset từ hình ảnh, đã khai báo MCP trong `.mcp.json`), các model mở ở trên làm phương án local hoặc dự phòng.

```
Screenshot / video gameplay (quay từ máy test)
   │
   ├─ B1. Thu thập: adb screenrecord / scrcpy, lấy frame bằng ffmpeg, khử trùng lặp bằng perceptual hash
   ├─ B2. Phân tích layout: Gemini vision / Claude chia vùng UI, nhân vật, nền, hiệu ứng, chữ → JSON bounding box
   ├─ B3. Tách: BiRefNet (tự động) → SAM 2 (chỉnh theo box) → PNG nền trong suốt
   ├─ B4. Làm sạch & vẽ lại: NodeCanvas (image→asset), upscale, vẽ lại phần bị che, xuất đúng style
   ├─ B5. Nâng cấp:
   │     • 2D: ghép sprite sheet từ chuỗi frame → animation; tách bộ phận để rig (Spine/DragonBones)
   │     • 3D: TRELLIS.2 / TripoSR / NodeCanvas → glTF, Blender retopo + bake
   │     • UI: chuyển thành 9-slice, đọc chữ bằng OCR, dựng lại layout (Unity UGUI/Godot Control)
   │     • Audio: Demucs tách voice/BGM/SFX từ video, Whisper làm transcript
   └─ B6. Gộp vào cùng manifest.json với `"origin": "regenerated"` và ảnh tham chiếu gốc, để không lẫn với asset gốc
```

### 7b.1 NodeCanvas MCP: danh sách tool (kiểm tra 2026-11-09)

Endpoint `https://node-canvas.replit.app/mcp` (khai báo trong `.mcp.json`, OAuth). Backend `status: ok`, version `cdd9cac-20261109021142`. Provider: **codex** (ChatGPT/Codex OAuth) đã kết nối; **gemini** (API key) chưa kết nối.

| Nhóm | Tool | Dùng trong nhánh B |
|---|---|---|
| Tài khoản/hệ thống | `whoami`, `auth_status`, `health`, `list_providers`, `list_users`, `audit_log` | Kiểm tra kết nối, chọn provider trước khi chạy job |
| Project | `create_project`, `get_project`, `list_projects`, `update_project`, `delete_project`, `share_project` | Mỗi game (hoặc mỗi màn hình) = 1 project NodeCanvas, lưu `project_id` vào manifest |
| Canvas/node | `get_canvas`, `list_node_types`, `add_node`, `update_node`, `delete_node`, `connect_nodes`, `disconnect_nodes` | Dựng graph tự động bằng code (xem các node bên dưới) |
| Upload/download | `create_upload_link` (ảnh PNG/JPEG/WebP hoặc `.glb`, qua `curl -F files=@...`), `import_image_data` (ảnh nhỏ base64), `create_download_link` (ảnh hoặc GLB) | B1 đẩy frame lên, B6 kéo kết quả về workspace |
| Asset | `list_assets`, `get_asset`, `get_asset_image`, `get_asset_palette`, `set_asset_tags`, `split_collection_by_tags` | Gắn tag, tách collection theo route `2d` / `3d-agent` / `3d-tripo` |
| Phân tích game | `analyze_game_logic`, `analyze_logic_node`, `ideate_logic_node`, `add_idea_prompts` | B2: hiểu gameplay + bố cục màn hình từ screenshot |
| Tách asset (Extract) | `detect_extract_node` (bounding box + layer sprite/ui/effect/background, `deliver`, `make3d`; `detail` = whole/pieces/parts), `build_extract_workflow` (crop + AI review + phân route, chạy nền), `extract_build_status`, `add_extract_asset` (thêm asset bị sót), `review_crop_collection`, `apply_crop_fixes` | B2–B3: thay/bổ sung cho BiRefNet + SAM 2 |
| Vẽ lại / gen | `run_generate_node`, `start_generation`, `get_generation`, `get_generation_tasks`, `list_generations`, `preview_generation`, `retry_generation`, `cancel_generation` | B4: asset sạch, đúng style, không bị che |
| Palette | `generate_palette`, `run_palette_node` | Giữ đúng bảng màu của game gốc |
| 3D | `run_model3d_node` (flow **Tripo** hoặc **Agent** dựng mesh kiểu Blender; có chế độ sửa model theo ảnh tham chiếu; GLB tại `/api/assets/{id}/model`) | B5 3D, song song với TRELLIS.2/TripoSR local |

Các loại node (`list_node_types`): `prompt`, `image`, `logic` (Game Logic), `palettegen`, `palette`, `collection` (Asset Collection), `extract` (Extract Assets), `adjust` (Edit Image), `generate` (Image generate), `output`, `model3d`, `model3dview`.

### 7b.2 Luồng gen asset từ screenshot qua NodeCanvas

```
frame.png ──create_upload_link──▶ asset_id
   │
   ├─ create_project("<game>-<screen>")
   ├─ add_node(image) + add_node(logic) ─ connect ─▶ analyze_logic_node     (B2: hiểu game, bố cục)
   ├─ add_node(extract) ◀─ image + logic
   │     └─ detect_extract_node(detail="pieces", provider_id="codex")       (B2: bbox, layer, make3d)
   ├─ build_extract_workflow(skip=[...])  → chờ → extract_build_status       (B3: crop + AI review + phân route)
   │     ├─ apply_crop_fixes / add_extract_asset nếu crop sai hoặc sót
   │     └─ trả về collection_node_id + generate_node_id
   ├─ palettegen ◀─ image + logic → run_palette_node ─▶ generate.palette    (giữ màu)
   ├─ run_generate_node(generate_node_id)                                   (B4: vẽ lại sạch, nền trong)
   ├─ split_collection_by_tags(["2d","3d-agent","3d-tripo"])
   │     └─ model3d ◀─ collection 3D → run_model3d_node                     (B5: GLB)
   └─ create_download_link(asset_id, kind="image"|"model") → workspace/<game>/regenerated/   (B6)
```

Quy tắc tích hợp:
- Lớp `NodeCanvasProvider` (trong `convertgame/ai/providers/`) bọc các tool trên; pipeline gọi qua MCP client Python, Claude Code gọi trực tiếp.
- Background (layer `background`) được NodeCanvas giữ lại thành **background plate** riêng; lưu thành asset nền trong manifest.
- Mỗi job lưu: `project_id`, `node_id`, ảnh đầu vào, prompt/tham số, `generation_id`, provider, output, để chạy lại được.
- Bước tốn quota (`detect_extract_node`, `build_extract_workflow`, `run_generate_node`, `run_model3d_node`) đi qua rate limiter ở mục 5; hết quota Codex thì chuyển `provider_id="gemini"` (cần kết nối Gemini API key trước).
- Ưu tiên tách bằng model local (BiRefNet/SAM 2) khi chỉ cần cắt nền đơn giản; dùng NodeCanvas khi cần hiểu ngữ cảnh game, vẽ lại phần bị che, hoặc dựng 3D.

Tiêu chí chất lượng: đúng kích thước pixel so với screenshot, alpha sạch (không viền), cùng palette/style; mỗi asset gen ra có ảnh so sánh trước/sau trong báo cáo HTML.

---

## 8. Lộ trình

| Giai đoạn | Thời gian (ước tính, 1–2 dev) | Kết quả |
|---|---|---|
| **M0 – Setup** | 3–5 ngày | Script tải tool (jadx, apktool, AssetRipper, Cpp2IL, Il2CppDumper, vgmstream, ffmpeg), workspace, CLI rỗng, log |
| **M1 – MVP Unity** | 2–3 tuần | Ingest + fingerprint + Unity (IL2CPP/Mono) + UnityPy export phẳng + AssetRipper project + audio vgmstream + manifest |
| **M2 – AI cơ bản** | 1–2 tuần | Provider Gemini + cache + rate limit; phân loại audio, tag sprite, Whisper transcript; báo cáo HTML |
| **M3 – MCP + Claude** | 1 tuần | MCP server, kịch bản Claude Code: tóm tắt code, GDD |
| **M4 – Engine khác** | 3–4 tuần | Cocos (XXTEA), Godot (gdsdecomp), Unreal (repak/FModel + quét AES), GameMaker |
| **M5 – Middleware & 2D anim** | 1–2 tuần | Wwise/FMOD/CRI, Spine/Live2D preview, Addressables remote/cache máy |
| **M6 – Web UI node-graph** | 2–3 tuần | Kéo thả APK, theo dõi pipeline, duyệt và sửa nhãn asset |
| **M6b – Nhánh B (ảnh → asset)** | 2–3 tuần | Thu frame, `NodeCanvasProvider` chạy luồng 7b.2 (extract → generate → model3d → download), BiRefNet/SAM 2 local, TRELLIS/TripoSR dự phòng, Demucs cho audio |
| **M7 – Rebuild nâng cao** | liên tục | Sửa shader, port sang Godot, AI hỗ trợ viết lại logic |

**Trạng thái (2026-11-09):** M0 xong. M1 xong phần lõi: ingest, fingerprint, UnityPy export, file rời, manifest, report, chạy trên Modal (`modal_app.py`). Rule & Feel (2026-11-10): `feel.py` (tham số thời gian, phân loại AnimationCurve bằng Hermite, animation clip, kênh phản hồi), `rules.py` (độ khó theo đặc trưng level + Spearman, Rule spec AI kiểu VGDL), `video.py` (ffmpeg đo nhịp độ + Gemini xem video / Claude xem khung hình); tab 🎮 trên giao diện. Phần AI chưa chạy thật (chưa có key trên server thử). Việc 4 "Unity project mở sạch lỗi" xong (2026-11-10): `unity_fix.py` (bỏ DLL khung rỗng của package, chọn phiên bản theo Editor đã cài / bảng LTS / kho của Unity, MD4 fileID để trỏ lại script, shader theo tên) + `ConvertGameFixer.cs` chạy trong Unity + xuất level JSON (`levels.py`). Đã thử trên Unity 6000.6 không giao diện: 648 script 0 lỗi, 34 script + 29/30 shader trỏ lại, dựng hình Level 5 không còn hồng. Việc 3 "nhánh NodeCanvas" xong: client MCP Python (SDK `mcp` 2.x) với OAuth 2.1 (đăng ký client động + PKCE) chạy ngay trong `convertgame ui`; tab 🪄 Ảnh → Asset gồm tải ảnh lên / chọn texture → nhận diện → build → vẽ lại → tải về; tự xoá quầng sáng; nhóm asset "Regenerated" trong manifest và GamePack. Đã thử thật qua MCP với splash Kitty Jam (5 asset). Ngày 2026-11-10: đã đăng nhập OAuth và chạy toàn luồng từ API của giao diện (logo Kitty Jam, khoảng 5,5 phút, 1 asset). Việc 2 "hiểu logic game" xong: Il2CppDumper 6.7.46 (dump.cs có RVA, script cho Ghidra/IDA), code map chỉ gồm code của game, game digest (scene/prefab kèm dữ liệu component, bảng level tự nhận theo nhóm prefab cùng cấu trúc), AI viết GDD (Claude `claude-opus-5-5` qua SDK chính thức hoặc Gemini), CodePack zip, tab Code & GDD trên giao diện. Bỏ 2.115 MonoBehaviour rỗng do build IL2CPP đã bỏ typetree (dữ liệu thật lấy từ YAML của AssetRipper). Kitty Jam có GDD mẫu ở `workspace/kittyjam/gdd.md`. Việc 1 "asset dùng được ngay" xong: audio → OGG (Kitty Jam 15 MB → 1,4 MB), sửa nhãn audio trên giao diện, AI gắn nhãn bằng Gemini (cần `GEMINI_API_KEY`), sprite cắt đúng khung gốc + pivot/9-slice/PPU + Unity `.meta`, GIF xem trước animation frame-by-frame. Giao diện web local (`convertgame ui`, FastAPI + 1 trang HTML) và GamePack zip (cấu trúc thư mục sẵn cho game + `assets.csv`) đã xong, kéo M6 lên sớm. AssetRipper 2.0.0 đã nối (chạy headless, điều khiển qua HTTP API `Reset → LoadFolder → Export/UnityProject`). Đã thử với Kitty Jam 0.9.3 (Unity 2022.3.50f1 IL2CPP): 2 scene, 146 prefab, 648 script stub, 0 lỗi. Còn thiếu trong M1: Cpp2IL/Il2CppDumper chạy riêng (để có `dump.cs`/địa chỉ hàm cho Ghidra), jadx, và chưa chạy thử trên Modal.

**Tiêu chí hoàn thành MVP:** với 3 APK Unity mẫu (1 Mono, 1 IL2CPP, 1 có Addressables), tool chạy 1 lệnh `convertgame run game.apk` ra: ≥95% texture/audio/mesh export được, project AssetRipper mở được trong Unity, manifest đầy đủ, báo cáo HTML.

---

## 9. Rủi ro & cách xử lý
- **Bundle/metadata bị mã hoá tuỳ biến** → module "decryptor plugin" theo từng game, kèm AI phân tích hexdump. Phương án cuối là dump từ bộ nhớ lúc chạy trên thiết bị test (Frida). Chỉ dùng cho game mình có quyền.
- **Phiên bản Unity mới/lạ** → theo dõi bản mới của AssetRipper/UnityPy, pin version trong `tools.lock`.
- **Free tier AI hết hạn mức** → heuristic/local trước, hàng đợi để chạy lại hôm sau, cho phép tự điền API key trả phí.
- **Tool bên thứ ba đổi CLI** → mỗi extractor có test bằng file mẫu nhỏ.
- **Pháp lý** → log nguồn gốc/quyền sử dụng cho từng game trong workspace; chế độ offline cho asset dưới NDA.
