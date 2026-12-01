# Источники кадров аватара

Растровые исходники сделаны встроенным ImageGen. `tools/render_voice_avatar_atlas.py`
использует последний вырез из `poses-v2.png` для всего движения. При наклоне голова,
шея и плечи поворачиваются вместе. Для подъёма и посадки деформируется нижняя
часть корпуса за неподвижными столом и ноутбуком из `office-v2.png`. При речи
кадры `mouths-v3.png` выравниваются по двум уголкам рта персонажа.

## Движение корпуса

Подъём, посадка и наклон перенесены с медианных траекторий пяти повторов из
`excel_Subject_12_before.mp4.xlsx` (30 кадров/с). Использованы высота бедра и
наклон корпуса, восстановленный по углу бедра и координатам колена и бедра.
Диапазоны подъёма по номерам кадров — 90–138, 187–235, 288–337, 382–430 и
480–526. Для посадки взяты 138–182, 236–277, 336–378, 430–467 и 526–569.
Длительность адаптирована для экрана киоска. Исходные кадры участников
отсутствуют в приложении.

Источник — A. Rizal, B. Erfianto, S. Hadiyoso, I. Istiqomah, *Sit-To Stand Video
with Landmark Dataset* (2024), версия 1.0, Telkom University Dataverse, CC0.
[DOI 10.34820/FK2/VAEGNR](https://doi.org/10.34820/FK2/VAEGNR).

## Импорт видеодубля

Один дубль снимается с неподвижной камерой. Персонаж сидит за ноутбуком, встаёт,
остаётся стоять и показывает небольшое приоткрытие губ, открытое «а» и округлённое «о»,
затем садится. В начале и конце оставьте паузу в сидячей позе. Перед посадкой
нужна короткая пауза стоя с закрытым ртом. Голова, плечи и ноутбук должны
помещаться в центральную квадратную область кадра.

Для сборки нужны FFmpeg, Pillow, NumPy и SciPy. Выберите время начала и конца
каждого движения и три кадра артикуляции из стоячей части. В координатах
центрального кадра после обрезки до 418 × 418 отметьте левый и правый углы рта
для конца подъёма и каждого кадра артикуляции.

```json
{
  "rise": [0.8, 3.2],
  "sit": [7.6, 10.1],
  "mouth": {
    "neutral": [[183, 109], [207, 107]],
    "small": {"time": 4.1, "corners": [[183, 109], [207, 107]]},
    "open": {"time": 5.2, "corners": [[182, 110], [208, 108]]},
    "round": {"time": 6.4, "corners": [[184, 110], [205, 108]]}
  }
}
```

```powershell
python tools/render_voice_video_atlas.py take.mp4 marks.json avatar-atlas.png --preview motion.webp
```

Сценарий проверяет стыки в спокойных позах. Рядом с PNG записывается
`avatar-atlas.json` с длительностями исходных движений. После просмотра перенесите
оба файла в `desktop/voice`. Распаковка видео выполняется только при подготовке
атласа. Звуковая дорожка дубля в приложение не входит.

### poses-between.png

> Produce a transparent animation sprite-sheet of new BETWEEN poses for the same photoreal man in the attached reference. The reference is the exact identity, clothing, camera and lighting: same dark-brown swept hair, teal overshirt, cream tee, charcoal trousers, warm front-left light. Output exactly SIX isolated individual photographs on a regular 3-column by 2-row grid in a 1536×1024 landscape canvas, true TRANSPARENT alpha, large empty gaps so no figures touch. Consistent full head and upper body scale as the reference. Do not just repeat the key poses. Fill these genuinely different incremental body poses in reading order: TOP LEFT (A) sitting at laptop, starts leaning forward on his own left side with hands beginning to lift; TOP MIDDLE (B) leans further over the table with both palms forward, shoulders moving briefly down, elbows bent; TOP RIGHT (C) presses away from the desk, pivots slightly forward from the hips, shoulders beginning to rise, elbows still bent, head looking ahead. BOTTOM LEFT (D) hips halfway up and shoulders higher, left palm just coming off the table while the right arm draws toward the hip; BOTTOM MIDDLE (E) almost standing, both hands withdrawing down beside his thighs with elbows a little bent and shoulders unfolding; BOTTOM RIGHT (F) just before the final upright pose, hips and legs mostly straight, head and shoulders naturally settling, hands loose near sides. Subtle believable human motion and relaxed face. The hands reach toward an invisible desk, never draw the desk. Keep all faces the same; no props, no background gradients, no cast shadows outside silhouette, no captions, no grids or borders. Professional cutout asset.

### mouths-v3.png

> Create one photography animation reference atlas containing exactly THREE photographic close-ups of the SAME male face in the reference, in a single row of three equal cells. Match the reference proportions, exact head rotation and mild roll (viewer-right lip corner higher, nose and chin matching that angle), neutral comfortable gaze, skin tone, soft warm light from upper left and facial identity. In each equal cell show from nose tip to below chin with some cheek width on both sides. Only the jaw and lips move by a SMALL amount while forming quiet Russian speech. Left cell: slightly parted lips with about 1mm dark opening. Middle: softly open vowel 'a', restrained opening, upper teeth very subtly visible. Right: small rounded vowel 'o', never exaggerated. Three subtle anatomically correct real mouth poses, no pasted isolated lips, no caricature, no smile added, no facial hair or moustache, no text, no frame borders, no straightening the reference head. Fixed crop and scale throughout.

### poses-v2.png

> A SINGLE photorealistic production sprite sheet, landscape 3:2. Exactly six rectangular cells in an equally spaced 3 columns × 2 rows grid. One isolated, uniform-scale repeat of the SAME real photographed fictional male university adviser in each cell. The attached drawing is only a reference for identity, choreography and outfit. Same normal person in all six: around 35, dark brown short swept hair, clean shaven, friendly natural face and small closed lips, dark desaturated teal overshirt open over ivory T-shirt and charcoal pants. Natural soft warm light from the upper left, professional head-on fixed camera, transparent alpha background and at least 6 percent clear gutters within every cell. All cells show the complete head and the whole torso, arms including hands if possible and tops of legs, equal face scale and consistent front-facing orientation. Key poses reading left to right on TOP row: (1) sitting with hips low, relaxed, wrists forward at keyboard height; (2) sitting and leaning slightly forward as if resting palms on table; (3) leaning further forward, weight shifting onto the feet, bent elbows. BOTTOM row: (4) lifting hips from the chair and starting to straighten knees, arms withdrawing from the table; (5) nearly upright, shoulders straightening, relaxed arms lowering by the hips; (6) fully upright standing comfortably, shoulders relaxed, arms held naturally beside the body. Each pose should be incremental and anatomically credible. Allow height of eye line to vary with the pose, preserve camera and actor scale. High realism, subtle skin detail, gentle office daylight. No props, table, chair, shadows outside person, text, grids, borders, placeholders, or checkerboard. Exactly six alpha-separated cutouts.

### office-v2.png

> Edit the square generated illustration into a believable high resolution photograph of the same calm university advising office. Keep the geometry of the fixed composition: camera straight-on at desk height, same intentional generous open space in the middle for a composited person, anonymous charcoal office chair lower center, pale warm wall, window and plant at left, shallow bookcase with books at right. Keep a wooden desk covering roughly the BOTTOM 17 percent of the frame with the same dark open laptop on the right, its screen back faces camera. The top of the laptop is at approximately 64 percent of the height; its silhouette should resemble the reference. Soft diffused daylight from upper left, muted beige/teal/wood tones and real tactile materials, thoughtful uncluttered setting. Clear edges with little visual noise. No people, text, brand logos, photo frames or legible book writing. Fixed square full-bleed composition, genuine natural editorial photograph without fur or CGI plastic textures.

### poses.png

> Use case: stylized-concept. Asset: three isolated animation key poses of exactly the man in the reference, one sprite sheet. The reference image is identity, wardrobe and art medium only. Preserve his recognizable dark brown swept hair, healthy normal facial structure, teal overshirt, ivory shirt. Same warm softly shaded gouache texture. Produce a wide landscape image with exactly THREE vertical equal cells in a single row with all three figures isolated against true fully TRANSPARENT alpha. Leave at least 8% of each cell as empty transparent gutters; do not let figures touch each other. Each framing is from top of head down to upper thighs, with head at same size in pixels throughout and facing toward camera. LEFT: seated, hips lowered, natural forward lean at waist, elbows bent and both forearms reaching gently forward to a laptop just below his waist (laptop is invisible, hands in natural typing pose). CENTER: halfway through pushing off the chair, bent gently forward at waist, hips straighter, arms on either side in front pressing the table below hip height, allow natural bent knees. RIGHT: fully standing, head upright, shoulders at rest, both arms lowered, hands near sides of upper legs. These must be clearly distinct convincing body poses, and same person. The hands should be calm normal anatomy and not point. Normal closed relaxed expression throughout. Do not draw desk, laptop, chair, background, shadow, ground, titles, borders, cells, labels, or text. Crisp edges of isolated sprites. Keep figures entirely within individual cells.

### office.png

> Use case: precise-object-edit. Asset: square unchanging background plate and stationary props for an illustrated 2D avatar scene. Image 1 is the edit target. Remove the entire person, including sleeves, arms, hands and neck, from this illustration. Fill in the revealed space with the same calm golden wall, soft daylight, and one ordinary muted charcoal office chair behind the desk. The empty chair is low in frame, around x48% y68%. Keep the same painted gouache medium, office room and softly lit shelves and window layout. Preserve the laptop and notebook near bottom in front of chair, laptop on right exactly in front of future seated avatar. Recompose a slightly wider square camera so that desktop surface is contained in lowest 24% of the image and the top edge of laptop is at about 64% image height. Keep the laptop dark brown charcoal with a clear simple straight silhouette. Leave the middle of frame open so a standing full torso can be placed behind the desk. Ordinary warm cream wall and a subtle angle of window on left. No person, no text, no extras. Full bleed square background, no transparency.

### mouths.png

> Use case: precise-object-edit. Asset: three small alpha cut-out lip articulation shapes for the rightmost illustrated man, in a single horizontal three-column sprite sheet. Match exactly the lips of the RIGHTMOST man in the reference, his soft understated painted gouache strokes, warm natural muted peach lips and golden light. Draw only three isolated front-facing adult male mouths, each with the anatomical lips and barely visible surrounding skin feathered out to fully TRANSPARENT alpha at all four edges. Do not include nose, chin, eyes, face outline, or teeth outside the lips. Keep their shape centered and same natural physical scale with generous transparent gaps between sprite cells. Left: slightly parted speaking lips with a narrow soft dark line. Center: mid-open relaxed A vowel, softly oval dark mouth interior, a slight line of upper teeth, subtle. Right: rounded O vowel, naturally pursed small opening. Keep it anatomically natural, subtle, neutral, clean texture. Not lipstick, not caricature, not broad smiles. No borders or labels, no backdrop. True transparency.
