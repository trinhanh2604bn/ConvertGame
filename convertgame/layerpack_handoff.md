# HANDOFF: Layer Viewer / Editor cho vật thể 3D rip từ game Unity

> Tài liệu này nằm trong mỗi **LayerPack** do ConvertGame tạo (`workspace/<game>/layerpack/`, hoặc
> `output/LayerPack.zip`). Nó là prompt bàn giao cho project **khác** sẽ xây công cụ xem và chỉnh từng lớp.
> ConvertGame chỉ chuẩn bị đầu vào. Không sửa gói này bằng tay: tạo lại bằng `convertgame layerpack <workspace>`.

## 1. Mục tiêu

Xây một công cụ mở được LayerPack, hiển thị từng vật thể 3D gần giống trong game gốc, và cho phép:

1. **Bật/tắt từng lớp** của material (base, shading ramp, rim, matcap, specular, emission, normal, occlusion,
   reflection, outline, …) để quan sát riêng từng lớp.
2. **Chỉnh tham số của từng lớp**: màu, ngưỡng ramp, độ mượt, texture, toggle. Kết quả cập nhật ngay.
3. **Xem kênh debug**: chỉ albedo, chỉ N·L, chỉ ramp, chỉ rim, normal, UV, vertex colour.
4. **Xuất lại** các thông số đã chỉnh (JSON cùng schema) để build game dùng.

Có hai đích, làm theo thứ tự:

- **A. Web viewer** (Three.js). Nhanh để xem và so sánh, chia sẻ được qua link.
- **B. Unity editor tool**. Dùng trong project Unity build lại game, giữ đúng cách chiếu sáng của URP.

## 2. Cấu trúc gói (schema 1)

```
index.json                 danh sách vật thể: name, prefab, tris, verts, materials, shaders, layers_on, fbx{ok,lost,after}
lighting.json              pipeline (URP asset + settings), mỗi scene: render_settings (ambient mode/màu, fog, skybox),
                           lightmaps, lights[{type,color,intensity,rotation(quaternion Unity),euler,shadows,
                           color_temperature}], cameras[...], not_captured[...]
shaders/<Shader>.json      Properties đã parse: name, display, type, default, range, keyword, toggle, inverted, enum, hdr
shaders/<Shader>.shader    file ShaderLab xuất từ AssetRipper (thường chỉ còn Properties, code là placeholder)
objects/<Name>/
  model.glb                hình học + các kênh glTF chuẩn + đèn chính của scene + extras
  model.fbx                cùng nội dung qua Blender 4.5 (texture nhúng, -Z forward, Y up)
  fbx_textures/            ảnh đã tách ra để FBX tham chiếu
  layers.json              DỮ LIỆU CHÍNH, xem mục 3
  textures/<slot>__<tên>.png   mọi texture các lớp dùng, mỗi slot một file
  preview.png              ảnh tham chiếu (chỉ lớp base, không ánh sáng toon)
  reskin/                  ĐẦU VÀO RESKIN, xem mục 3b
  constraints.json         những gì reskin phải giữ + ngân sách, xem mục 3c
dependencies.json          texture/material/mesh → những vật thể dùng nó (đổi 1 texture ảnh hưởng ai)
environment/               cubemap reflection probe của scene (môi trường phản chiếu)
vfx/<Hiệu ứng>/            particle system: vfx.json, gradients/, textures/ (+ frames/ flipbook), swatches.png (mục 3d)
2d/sprites.json, sprites/  mọi sprite cắt sẵn: rect, pivot, PPU, viền 9-slice, import (mục 3e)
2d/layered/<Tên>/          đối tượng ghép nhiều SpriteRenderer: layers.json + composite.png
ui/<Màn hình>/             cây uGUI: ui.json + layout.png (ảnh xem trước gần đúng)
rigs/<Tên>/                vật thể có xương: model.glb (skin + animation), model.fbx, rig.json, layers.json (mục 3f)
```

### 2.1 `model.glb`

- Toạ độ đã chuyển từ Unity (tay trái) sang glTF (tay phải): lật trục X và đảo thứ tự tam giác.
- Có trong glTF:
  - `baseColorTexture`, cộng `KHR_texture_transform` lấy từ `_ST` của Unity. Phép đổi là
    `offset_y = 1 - scale_y - offset_y`.
  - `normalTexture` và `occlusionTexture` nếu lớp đó bật.
  - `emissiveFactor` và `KHR_materials_emissive_strength` khi màu HDR lớn hơn 1.
  - `KHR_materials_unlit`, `alphaMode`, `alphaCutoff`, `doubleSided` (lấy từ `_Cull`).
  - `TEXCOORD_1` (uv1/lightmap UV).
- Vertex colour:
  - Ghi vào `COLOR_0` khi shader thực sự dùng nó.
  - Nếu không, ghi vào `_UNITY_COLOR` để viewer không vô tình nhân màu.
- Material extras: `{"convertgame": {"material", "shader", "layers": [{"id", "enabled"}]}}`.
- Đèn: `KHR_lights_punctual` gồm các đèn đang bật của scene gameplay (tên `Scene:Light`).

### 2.2 `model.fbx`

- FBX chỉ chứa slot chuẩn của Principled: base, normal, emission, alpha.
- Lớp toon (ramp, rim, matcap, outline) **không có** trong FBX. Phải lấy từ `layers.json`, xem `not_in_fbx`.
- Material Unlit được gắn custom property `cg_unlit = 1`. Extras của glTF thành custom properties dạng chuỗi JSON.
- `index.json → objects[].fbx` ghi kết quả kiểm tra round-trip: Blender đọc lại FBX và đếm mesh, đỉnh, material,
  ảnh, UV và màu đỉnh. `ok=false` kèm `lost=[...]` nghĩa là FBX bị mất thứ gì đó; khi đó dùng GLB.

## 3. `layers.json`: một vật thể

```jsonc
{
  "schema": 1, "object": "Apricot", "tris": 906, "verts": 759, "uv_sets": 2, "vertex_colors": true,
  "files": {"glb": "...", "fbx": "...", "preview": "..."},
  "materials": [{
    "name": "Apricot_1x1",
    "record": {                       // bản chụp nguyên vẹn của .mat
      "shader": {"name": "Toony Colors Pro 2/Hybrid Shader 2", "guid": "...", "stub": true,
                 "source": "placeholder (Properties only)", "pack_file": "shaders/....json"},
      "textures": {"_BaseMap": {"guid": "...", "st": [sx, sy, ox, oy], "pack_file": "objects/.../textures/BaseMap__x.png"}},
      "floats": {...}, "ints": {...}, "colors": {"_HColor": [r,g,b,a]},
      "keywords": [...], "keywords_inactive": [...], "render_queue": 2000, "tags": {...}, "disabled_passes": [...]
    },
    "layers": [{                      // thứ tự = thứ tự ưu tiên phân loại, không phải thứ tự trộn
      "id": "rim", "label": "Rim light", "blend": "add: …", "enabled": true,
      "why": "keyword TCP2_RIM_LIGHTING bật", "confidence": "high|medium|low",
      "gate": ["_UseRim"],            // property bật/tắt lớp
      "features": [{"gate": "...", "enabled": false, "why": "..."}],   // toggle phụ trong lớp
      "params": [{"name": "_RimColor", "display": "Rim Color", "type": "Color", "value": [..], "default": "...",
                  "range": [min,max], "hdr": true, "keyword": "...", "enum": [...], "selected": "...",
                  "pack_file": "...png nếu là texture"}]
    }],
    "unknown": [...],                 // property chưa xếp được lớp nào: hiện riêng trong UI, không được bỏ
    "shader_family_note": "công thức gợi ý của họ shader",
    "in_gltf": {"base_texture": true, "normal": false, "emission": false, "alpha_mode": "OPAQUE", "unlit": false,
                "vertex_colors_attribute": "COLOR_0"},
    "not_in_fbx": ["shading", "rim", "matcap", ...]
  }]
}
```

Các `id` lớp: `outline, reflection, rim, matcap, emission, normal, occlusion, specular, shading, indirect, detail,
vertex_color, base, surface`.

- Các lớp `base`, `surface`, `shading`, `indirect` luôn chạy, trừ shader Unlit (lúc đó `shading` và `indirect` tắt).
- `confidence=low` nghĩa là ConvertGame đoán từ tên hoặc texture. UI nên hiển thị dấu "?" cho những lớp này.

## 3b. `reskin/`: đầu vào cho reskin (tính chính xác từ hình học, không phải AI đoán)

```
reskin.json      levels[1..5 recolor/retexture/material/style/geometry: feasible + notes], may_change, must_keep,
                 bounds_unity (min/max/size/centre/pivot), palette_visible[{hex, share}],
                 material_colours[{material, property, layer, rgba, hex}], uv[...], shared_textures, views{cameras,
                 matid_legend}
palette.png      dải màu chiếm tỉ lệ trên bề mặt nhìn thấy (albedo, không bóng)
uv/<tex>__wire.png      lưới UV phủ lên đúng lưới pixel của texture (trong suốt) → overlay khi vẽ lại
uv/<tex>__islands.png   mỗi UV island một màu        uv/<tex>__mask.png   texel vật thể này dùng (trắng)
uv/<tex>__parts.png     ID map theo submesh/material  uv/<tex>__vcolor(_a).png  vertex colour nướng vào UV
uv/<tex>__preview.png   texture + lưới, ảnh nhỏ cho người xem
views/<view>_{albedo,normal,depth,matid}.png   4 góc: front, right, back, three_quarter (512 px, nền trong suốt)
```

- `uv[]`: texture, size, materials, tiling_offset, `tiled_or_outside_0_1`, islands, triangles, coverage,
  `texel_density_px_per_unit`, vertex_color.
- Camera của views là orthographic. `views.cameras[view]` có yaw, pitch, `pixels_per_unit`, `centre_unity`, để
  **chiếu ngược** ảnh sinh từ view lên UV:
  - Với mỗi texel trong mask: lấy vị trí 3D → chiếu theo camera → lấy màu ảnh mới.
  - Kiểm tra depth để bỏ phần bị che. Trộn nhiều view theo độ hướng của normal.
- Quy ước ảnh:
  - `albedo` = texture × màu material, đã áp tiling/offset, **không có ánh sáng**. Đưa ảnh này cho AI, không đưa
    ảnh render có bóng, để tránh nướng bóng vào base colour.
  - `normal`: R = phải, G = lên, B = hướng camera.
  - `depth`: gần = trắng. Cả hai theo quy ước ControlNet.
- `shared_textures` / `dependencies.json`: texture dùng chung (atlas) thì vẽ lại sẽ đổi cả các vật thể kia.
  UI phải cảnh báo, hoặc cho tách texture riêng.

Việc của project editor cho reskin:
1. Tab "Reskin" cho mỗi vật thể, hiện các mức trong `levels` (đánh dấu feasible/notes).
2. **Recolor** (L1):
   - Đổi palette, hoặc từng `material_colours`.
   - Hue/sat/value shift texture trong `mask`, giữ nguyên vùng ngoài mask.
3. **Retexture / Style** (L2, L4):
   - Xuất gói prompt: albedo + normal + depth + matid của mỗi view, cộng UV wire/mask.
   - Nhận ảnh mới, chiếu ngược lên UV, rồi ghép vào texture gốc trong vùng mask.
   - Xem trước bằng uber-material.
4. **Validator**: chạy validator của ConvertGame (mục 3c) trước khi bàn giao bản reskin; UI hiển thị kết quả.

## 3c. `constraints.json`: những gì reskin phải giữ + validator

```
textures[]   material, slot, name, guid, pack_file, size, mode, gpu_bytes,
             import{type, srgb, mipmaps, filter, aniso, wrap_u/v, max_size, readable, alpha_usage, alpha_is_transparency,
                    build_format (định dạng nén thật trong bản build, vd ASTC_6x6), bits_per_pixel,
                    platform_overrides, sprite{pixels_per_unit, pivot, border_lbrt}}
physics      colliders[{object, type, enabled, trigger, size|radius|height|mesh, centre_prefab, scale_in_prefab,
                        convex, physic_material}], rigidbodies[{object, type, mass, drag, usegravity, iskinematic, …}]
layers_tags  [{layer, tag}]         components  {tên script/component: số lượng}
budget       tris, verts, submeshes (≈ draw call), materials, textures, texture_gpu_bytes, max_texture_size
bounds_unity min/max/size/centre/pivot      rules[]
```

**Validator.** Bản reskin là một thư mục cùng bố cục với LayerPack. Chỉ cần đưa các file đã đổi, ví dụ
`objects/<Name>/textures/*.png`, `model.glb` và `layers.json`.

- Cách chạy:
  - CLI: `convertgame validate-reskin workspace/<game> <thư mục bản reskin> --out report.md`
    (exit code 1 nếu có lỗi).
  - API: `POST /api/jobs/<id>/layerpack/validate`, gửi file zip.
  - Giao diện ConvertGame: menu **⬇️ Tải về**, chọn **✅ Kiểm tra gói reskin**.
- Mỗi lần kiểm tra cho kết quả pass, warn hoặc fail, gom theo các nhóm checklist QA: Technical, Visual Quality,
  Performance, Gameplay & Delivery.

| Kiểm tra | Mức |
|---|---|
| Texture đổi tên hoặc là file mới | fail |
| Texture khác kích thước | fail |
| Kênh alpha đổi | warn |
| Pixel thay đổi nằm ngoài UV mask | warn |
| Texture dùng chung (liệt kê vật thể bị ảnh hưởng) | warn |
| Normal map | nhắc giữ dữ liệu tuyến tính |
| GLB: tris vượt ngân sách quá 10% | fail |
| GLB: số material slot khác | fail |
| GLB: mất UV0 | fail |
| GLB: UV đổi | warn |
| GLB: bounds lệch hơn 15% | warn |
| GLB: bounds lệch hơn 50% | fail |
| GLB: pivot dịch | warn |
| `layers.json`: mất property | fail |
| `layers.json`: đổi shader | warn |
| `constraints.json`: physics, layer/tag hoặc script khác bản gốc | fail |
| `vfx.json`: đổi duration, looping, startLifetime, emission, shape, sub-emitter, maxParticles, số system | fail |
| VFX/sprite: file ảnh mới hoặc khác kích thước | fail |
| sprite 9-slice hoặc dùng chung atlas | warn |
| `ui.json` / `2d/layered`: cây phần tử khác, đổi anchor/vị trí/thứ tự vẽ | fail |
| `ui.json`: đổi nội dung text | warn |
| rig: tên/thứ tự xương hoặc tên clip khác | fail |

Project editor có thể tự kiểm tra trong UI bằng cùng các quy tắc này, đọc từ `constraints.json`.

## 3d. `vfx/`: hiệu ứng hạt (ParticleSystem)

Mỗi prefab có ParticleSystem là một hiệu ứng; trong scene, mỗi GameObject gốc là một hiệu ứng (`Gameplay__WinParticles`).

```jsonc
{
  "systems": [{
    "path": "Box_..._1x1/Smoke", "transform": {...}, "sub_emitters": [...],
    "main": {"duration", "looping", "prewarm", "play_on_awake", "start_delay", "simulation_space", "max_particles"},
    "modules": {                       // chỉ module đang bật (InitialModule luôn có)
      "InitialModule": {"startLifetime": {"mode": "random_between_constants", "min": .4, "max": .6},
                        "startColor": {"mode": "gradient", "gradient": {"color_keys": [...], "alpha_keys": [...],
                                       "png": "gradients/....png"}}, ...},
      "EmissionModule": {"rateOverTime": {...}, "m_Bursts": [{"time", "count", "cycles", "interval"}]},
      "ShapeModule": {"type_name": "circle", "angle", "radius", ...}, "ColorModule": {"gradient": ...},
      "SizeModule": {"curve": {"mode": "curve", "multiplier", "keys": [{"time", "value", "in_slope", "out_slope"}]}},
      "UVModule": {"tilesX", "tilesY", "animationType", ...}, ...
    },
    "renderer": {"render_mode": "billboard", "sorting_order", "max_particle_size", ...},
    "materials": [{"name", "shader", "colors", "textures": {"_BaseMap": {"file": "textures/..."}}}]
  }],
  "colours": [{"path": "systems[0].modules.ColorModule.gradient.gradient.color_keys[0].rgb", "hex", "what"}],
  "textures": [{"file", "size", "used_by", "flipbook": {"tiles", "frame_size", "frames": [...]}, "builtin": {...}}],
  "reskin": {"may_change": [...], "must_keep": [...]}
}
```

- MinMaxCurve có 4 mode: `constant`, `curve` (multiplier × keys), `random_between_curves`, `random_between_constants`.
  MinMaxGradient có 5 mode: `color`, `gradient`, `random_between_colors`, `random_between_gradients`, `random_color`.
  Key `time` đã chuẩn hoá về 0..1 (tuổi hạt).
- `colours[]` là **danh sách recolour**. Đổi lửa thành băng thì sửa từng mục theo `path`, rồi ghi lại `vfx.json`.
  Màu cuối cùng của hạt = startColor × Color over Lifetime × màu material × texture.
- Texture `builtin` (ví dụ `Default-Particle` của Unity) **không có trong file rip**. Gói chỉ có ảnh thay thế xấp xỉ
  (đĩa trắng mờ dần) để có cái mà vẽ lại.
- Không có mô phỏng. Viewer web tự phát lại hạt từ tham số (ví dụ three.quarks). Unity gán lại vào ParticleSystem.

## 3e. `2d/` và `ui/`: sprite, lớp 2D, giao diện

- `2d/sprites.json` có một mục cho mỗi sprite:
  - `rect`: x, y, w, h trong texture (y tính từ dưới lên).
  - `pivot` (0..1) và `pixels_per_unit`.
  - `border_lbrt`: trái, dưới, phải, trên (px). `nine_slice=true` thì góc giữ nguyên, cạnh và phần giữa kéo giãn.
  - `same_texture`: các sprite cắt cùng một atlas.
  - `texture_import`: định dạng nén, max size, filter.
  - `used_by`: những nơi dùng sprite này.

  Vẽ lại sprite phải **giữ kích thước px và pivot**.
- `2d/layered/<Tên>/layers.json` có một mục cho mỗi SpriteRenderer, theo thứ tự vẽ (`draw_index`):
  - `sprite_file`.
  - `position`, `rotation_z`, `scale` (toạ độ thế giới tính từ gốc).
  - `sorting_layer_index` và `sorting_order`.
  - `tint`, `flip`, `draw_mode` và `size`.

  `composite.png` là ảnh ghép để so.
- `ui/<Màn>/ui.json` là cây uGUI phẳng (`parent`, `depth`). Mỗi phần tử có:
  - `rect`: anchor_min/max, anchored_position, size_delta, pivot, scale. Đây là giá trị gốc.
  - `computed_rect` [x, y, w, h], tính từ anchor để xem trước. Không tính Layout Group và xoay.
  - `components`, có thể gồm:
    - Image: sprite, `simple/sliced/tiled/filled`, color, fill.
    - Text hoặc TextMeshPro: text, font, size, color, outline.
    - Selectable: màu các trạng thái normal/pressed…
    - Canvas và CanvasScaler: reference resolution.

  `texts[]` và `colours[]` là danh sách để đổi style. `layout.png` là ảnh xem trước, **không phải ảnh chụp game**.
- Bỏ qua prefab `DebugUI*` vì đó là UI debug của URP. Các khối SRDebugger (Console, Profiler, PinEntry…) vẫn được
  xuất. Producer quyết định có reskin chúng không.

## 3f. `rigs/`: vật thể có xương và animation

- Nguồn: mọi SkinnedMeshRenderer, cả trong scene. Smash Fest có `Gameplay__RigCannon`: 3 xương, 2 clip.
- `model.glb` gồm:
  - Mesh ở bind pose, có `JOINTS_0` và `WEIGHTS_0` (đã chuẩn hoá).
  - `skins[0]`, với inverse bind matrices lấy từ `m_BindPose` (đã lật X).
  - Mọi transform dưới gốc thành node.
  - Mỗi clip mà Animator dùng thành một `animation`. Clip được lấy mẫu theo `sample_rate`, dùng tiếp tuyến
    Hermite như Unity, và ghi ra dạng LINEAR. Euler (ZXY) đã đổi sang quaternion.
- `model.fbx` cũng qua Blender: armature cộng action đã bake. Validator của bước FBX đếm xương, mesh có skin và
  số action.
- `rig.json` gồm:
  - `bones`: path, parent, TRS local hệ Unity.
  - `skins`: bones, root_bone, bind_poses, max_influences.
  - `animator.controller.states`: name, **speed** (ví dụ 10000 = nhảy tức thì), default, clip.
  - `clips`: length, loop, curves, float_curves, events, `unbound_paths`.
- Reskin rig phải **giữ tên xương, cây xương, bind pose, tên clip và nhịp**. Đổi hình mesh thì phải làm lại skin
  weights theo đúng xương.

## 4. Giới hạn của dữ liệu nguồn (đọc kỹ)

- **Shader không có code.** AssetRipper bản Free chỉ xuất khối `Properties`; phần thân là placeholder
  `DummyShaderTextExporter`.
  - Viewer phải **viết lại shader** theo `shader_family_note` và tài liệu công khai của shader đó (mục 7).
  - Không có cách khôi phục chính xác 100%. Mục tiêu là giống khi so cạnh nhau với `preview.png` và video gameplay.
- **Shader Graph:** chỉ còn Properties, đồ thị node gốc không có. Đoán công thức từ tên property: `_Gradient*`,
  `_Fresnel*`, `_Alpha*`.
- **Ambient:**
  - Đọc `lighting.json → scenes[].render_settings.ambient_mode_name`.
  - `skybox`: ánh sáng môi trường lấy từ skybox (builtin hoặc material). Dùng màu trung bình hoặc env map thay thế.
  - `trilight`: dùng 3 màu sky/equator/ground.
- **Reflection probe**: cubemap ở `environment/`; bố cục và thứ tự mặt ghi trong `lighting.json → reflection_probes` (Smash Fest: dải dọc 6 mặt 128 px, +X −X +Y −Y +Z −Z).
- **Chưa thu thập:** volume post-processing, light probe SH, lightmap. Xem `not_captured`.

## 5. Việc cần làm: A. Web viewer (Three.js r16x+, WebGPU/WebGL2)

1. Load `index.json`, hiện danh sách vật thể kèm `preview.png`.
2. Load `model.glb` bằng `GLTFLoader`. Đọc `layers.json` của vật thể và gắn vào từng mesh theo tên material.
3. **Uber-material cho mỗi họ shader:**
   - Viết bằng TSL (`three/tsl`, `NodeMaterial`), hoặc bằng `onBeforeCompile` + `#define` nếu dùng WebGL renderer cũ.
   - Mỗi lớp là một hàm node riêng có uniform `enabled`, để bật/tắt không phải compile lại shader.
   - Thứ tự trộn cho TCP2:
     `albedo = base × vertexColor? → shading ramp (lerp SColor..HColor) × lightColor + indirect → + specular → + rim
     → matcap (add/replace × mask) → + emission → alpha/cull`.
   - Outline là một mesh thứ hai:
     - Đẩy đỉnh theo pháp tuyến một đoạn `_OutlineWidth`, `side: BackSide`, màu `_OutlineColor`.
     - Có thể dùng `three/addons/effects/OutlineEffect` làm tham khảo.
4. **Panel lớp** (giống Photoshop layer):
   - Mỗi lớp có checkbox, slider/màu/texture picker cho `params`, tooltip hiện `why`, và nhãn `confidence`.
   - Property trong `unknown` hiện trong nhóm "Chưa phân loại".
5. **Chế độ debug:**
   - Các chế độ: albedo, N·L, ramp, rim mask, normal, UV0/UV1, vertex colour, alpha.
   - Tham khảo: Khronos glTF Sample Viewer (debug channels), Babylon.js `PBRMaterial.debugMode`.
6. **Ánh sáng:**
   - Dựng đèn từ `lighting.json`. GLB đã có sẵn `KHR_lights_punctual`.
   - Nếu `use_color_temperature`, đổi Kelvin sang RGB rồi nhân với `color`.
   - Có toggle "đèn gốc / đèn studio".
7. Nút **So sánh** đặt cạnh `preview.png` hoặc ảnh chụp game. Nút **Export** ghi `layers.json` đã chỉnh, cùng schema,
   thêm trường `edited: true`.
8. **VFX:**
   - Dựng lại hạt từ `vfx.json`, ví dụ bằng three.quarks.
   - Bảng `colours[]` có color picker, kèm nút hue-shift cả hiệu ứng.
   - Thay texture hoặc flipbook theo đúng lưới.
9. **2D/UI:**
   - Panel lớp theo `draw_index`. Ẩn/hiện từng lớp.
   - Kéo thả sprite mới, kiểm tra kích thước px và pivot.
   - Xem 9-slice bằng cách kéo giãn khung.
10. **Rig:** phát từng `animations[]` của GLB (AnimationMixer) và hiện state speed từ `rig.json`.

## 6. Việc cần làm: B. Unity editor tool (Unity 2022.3+/6, URP)

1. Import GLB bằng **glTFast** (`com.unity.cloud.gltfast`), hoặc dùng `model.fbx` khi cần pipeline FBX chuẩn.
2. **Uber-shader HLSL cho URP**, một cho mỗi họ shader:
   - Mỗi lớp có `#pragma shader_feature_local _LAYER_RIM` (tương tự cho các lớp khác) cộng một float toggle.
   - Tên property **giữ nguyên** như trong `layers.json` (`_HColor`, `_RampThreshold`, …), để copy giá trị 1-1.
3. Script `LayerPackImporter`:
   - Đọc `layers.json`, tạo material và gán đúng property, keyword và render queue.
   - Đặt `_ST` từ `record.textures[*].st`.
4. Cửa sổ `EditorWindow` "Layer Inspector":
   - Liệt kê các lớp với toggle (bật/tắt keyword) và chỉnh tham số.
   - Có nút "Solo" để chỉ hiện một lớp.
   - Debug view dùng Rendering Debugger của URP, hoặc biến `_DebugLayer` trong uber-shader.
5. Dựng lại ánh sáng từ `lighting.json`:
   - Directional light dùng quaternion Unity gốc. Field `rotation` đang ở hệ Unity, không cần đổi trục.
   - Ambient mode, shadow strength và các thiết lập URP asset quan trọng.

## 7. Tham khảo

- glTF 2.0 và các extension `KHR_texture_transform`, `KHR_materials_unlit`, `KHR_materials_emissive_strength`,
  `KHR_lights_punctual`: https://github.com/KhronosGroup/glTF
- glTF Sample Viewer (debug channels): https://github.com/KhronosGroup/glTF-Sample-Viewer
- Three.js TSL / NodeMaterial: https://threejs.org/docs/ (mục TSL), examples `webgpu_*`
- Unity glTFast: https://docs.unity3d.com/Packages/com.unity.cloud.gltfast@latest
- URP shader keyword `shader_feature_local`:
  https://docs.unity3d.com/Manual/SL-MultipleProgramVariants.html
- Toony Colors Pro 2 (tài liệu công khai, dùng để hiểu công thức; không copy code thương mại):
  https://jeanmoreno.com/unity/toonycolorspro/doc/
- Agent tooling (bên thứ ba: **đọc code và review trước khi cài**; không cài tự động):
  CoplayDev/unity-mcp, IvanMurzak/Unity-MCP, ahujasid/blender-mcp, CloudAI-X/threejs-skills.

## 8. Tiêu chí nghiệm thu

1. Mở được mọi vật thể trong `index.json` mà không lỗi console. Vật thể có `fbx.ok=false` vẫn mở được bằng GLB.
2. Mỗi lớp có `enabled=true` trong `layers.json` hiển thị đúng trạng thái ban đầu. Tắt một lớp thì chỉ phần
   đóng góp của lớp đó mất đi; các lớp khác không đổi.
3. Đặt tất cả tham số về giá trị trong `record` thì ảnh render giống ảnh game (so cạnh nhau, người duyệt chấp nhận).
4. Export rồi import lại `layers.json` thì kết quả y hệt (round-trip, không mất property nào, kể cả `unknown`).
5. Không tự sửa giá trị gốc: mọi giá trị mặc định lấy từ `record`, không tự tính hay "làm đẹp".
5b. VFX, 2D/UI và rig đã sửa chạy qua `validate-reskin` không có ❌. Riêng clip phát trong viewer phải khớp độ
    dài trong `rig.json`.
6. Những quyết định về phạm vi, art style và việc dùng shader thương mại phải hỏi người dùng (producer). Agent không tự chốt.
