# Screening model — how it was built

The console's visitor screening (`x2console/screening.py`, page **D1 → Screening**) runs one small detector,
`data\models\screening\screening.onnx`, on this PC's CPU with onnxruntime. It finds **person, sunglasses, glasses,
hat, helmet, face_mask, balaclava**; the console then gives each person a tier from what is on their head:

| Tier | Default rule | What the console does |
|---|---|---|
| 🟢 green | nothing on the list (clear glasses are fine) | box only |
| 🟡 yellow | sunglasses, a hat/cap, a helmet or a face mask (PM2.5) | noted, with a snapshot |
| 🟠 orange | a balaclava, or 2+ things that hide the face (helmet + mask, mask + sunglasses) | a warning, snapshot to review |
| 🔴 red | a knife or a gun — from the **D1's own weapon model** (`d1\models\best.pt`), unchanged | a banner on every page, with an alarm, until answered |

The tier of each thing is set on the Screening page (saved in `data\screening\rules.json`). Nothing identifies a
person; a tier is about what the camera sees someone wearing. The D1 code in `d1\` is not changed: screening reads
the D1 server's `/preview` stream, and red comes from the D1 server's `/api/events`.

The weights, datasets and pictures are **not** in Git (`data\` is ignored); only these scripts are.

## Rebuild it

Everything runs on a PC with an NVIDIA GPU, in a work folder outside the repository (here `C:\X2\screening_train`).
Run each script with `python -I` and paths as arguments; downloaded files stay in their own folders.

```powershell
cd C:\X2\screening_train
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install torch==2.14.1 torchvision==0.29.1 --index-url https://download.pytorch.org/whl/cu130
.venv\Scripts\python.exe -m pip install ultralytics==8.4.208 transformers onnx onnxslim onnxruntime huggingface_hub pyarrow lap
$T = "C:\X2\Merging_X2_D1\tools\screening"
```

1. **Sources → manifests** (one JSON line per picture: file, boxes, and which classes the source draws on every picture)
   ```powershell
   .venv\Scripts\python.exe -I $T\oi_build.py --oi-dir downloads\openimages --out work
   .venv\Scripts\python.exe -I $T\src_prepare.py mask_kaggle --dir downloads\hf\mask_kaggle --out work
   .venv\Scripts\python.exe -I $T\src_prepare.py mask_rf --dir downloads\hf\mask_rf --out work
   .venv\Scripts\python.exe -I $T\src_prepare.py helmet --zip downloads\hf\helmet\helmet-detection-dataset.zip --out work
   .venv\Scripts\python.exe -I $T\src_prepare.py skimask --dir downloads\hf\skimask --out work
   ```
2. **Teachers fill the classes a source does not draw** (GPU), then thresholds and clean-up
   ```powershell
   .venv\Scripts\python.exe -I $T\autolabel.py infer --work work --teachers teachers
   .venv\Scripts\python.exe -I $T\autolabel.py merge --work work
   .venv\Scripts\python.exe -I $T\contact_sheet.py --manifest work\labeled\skimask.jsonl --out qa\balaclava.jpg --only balaclava
   ```
3. **Dataset, training, test, export**
   ```powershell
   .venv\Scripts\python.exe -I $T\build_dataset.py --work work --out dataset
   .venv\Scripts\python.exe -I $T\train.py train --data dataset\data.yaml --base teachers\yolo26s.pt --project runs --name screening_v1
   .venv\Scripts\python.exe -I $T\train.py test --weights runs\screening_v1\weights\best.pt --data dataset\data.yaml
   .venv\Scripts\python.exe -I $T\train.py export --weights runs\screening_v1\weights\best.pt --to C:\X2\Merging_X2_D1\data\models\screening
   ```

## The weapon model (`weapons.onnx`: gun, knife, phone)

The D1's own `d1\models\best.pt` (gun, knife) rang for a phone in a hand and for a motorcycle mirror. The console can
run a second model of its own instead (setting **เตือนแดงมาจาก** on the Screening page; "auto" uses it while screening
runs and falls back to the D1's events otherwise). It is trained with the same scripts, profile `weapons`, and learns
**phone** as a class of its own plus pictures of look-alikes nobody should call a weapon (cameras, microphones,
motorcycles, umbrellas, pens, remote controls, scissors, torches, hair dryers, bags of chips, ...):

```powershell
.venv\Scripts\python.exe -I $T\oi_build.py --oi-dir downloads\openimages --out work_weapons --profile weapons
.venv\Scripts\python.exe -I $T\src_prepare.py yolo --dir downloads\weapons\haris --out work_weapons --name haris --map "0:gun,1:knife" --labeled gun,knife --license "CC BY 4.0" --split-dirs
.venv\Scripts\python.exe -I $T\src_prepare.py yolo --dir downloads\weapons\sim_atm --out work_weapons --name sim_atm --map "2:gun,3:knife" --labeled gun,knife --license "CC BY-NC 4.0"
.venv\Scripts\python.exe -I $T\autolabel.py infer --work work_weapons --teachers teachers --profile weapons
.venv\Scripts\python.exe -I $T\autolabel.py merge --work work_weapons --profile weapons
.venv\Scripts\python.exe -I $T\build_dataset.py --work work_weapons --out dataset_weapons_v1 --classes gun,knife,phone
# weapons_v0: teachers\yolo26s.pt, 50 epochs, built before the Haris set was added (dataset_weapons_v0).
# weapons_v1 (in the console until 2026-12-22, kept as weapons_v1.onnx): v0 + 30 epochs with the Haris set (+3,012 pictures with a knife, mostly in a hand)
.venv\Scripts\python.exe -I $T\train.py train --data dataset_weapons_v1\data.yaml --base runs\weapons_v0\weights\best.pt --project runs --name weapons_v1 --epochs 30
.venv\Scripts\python.exe -I $T\train.py test --weights runs\weapons_v1\weights\best.pt --data dataset_weapons_v1\data.yaml
.venv\Scripts\python.exe -I $T\train.py export --weights runs\weapons_v1\weights\best.pt --to C:\X2\Merging_X2_D1\data\models\screening --name weapons.onnx
.venv\Scripts\python.exe -I $T\compare_weapons.py --old C:\X2\Merging_X2_D1\d1\models\best.pt --extra v0=runs\weapons_v0\weights\best.pt --new runs\weapons_v1\weights\best.pt --new-tag v1 --dataset dataset_weapons_v0 --oi-dir downloads\openimages --out reports\weapons_v1 --field testcam\field
.venv\Scripts\python.exe -I $T\sweep_threshold.py --weights runs\weapons_v1\weights\best.pt --dataset dataset_weapons_v1 --only-source haris --oi-dir downloads\openimages --out reports\knife_sweep\v1_setB.json
```

**weapons_v2** (trained 2026-12-21, **not installed**) is v1 plus 4,330 pictures with no weapon. They are the things v1
rang red for: helmets on their own, backs of heads, musical instruments, bicycles, bats and rackets.
`lookalikes.py` picks them:
- the helmet set's pictures, with the ones v1 calls a weapon first;
- new Open Images look-alikes.

All of v1's pictures keep their split. It was fine-tuned for 20 epochs from v1. Results
(`C:\X2\screening_train\reports\BENCHMARK_weapons_v2.md`):
- Helmet pictures that ring red: 8.3% → 1.0%.
- New look-alikes that ring: 9.1% → 2.6%.
- Knives and guns found on sets A and B: the same or higher.
- But 2 of the 4 field knives no longer ring: the duck carving, and the knife held by the fingers.

```powershell
.venv\Scripts\python.exe -I $T\lookalikes.py oi --oi-dir downloads\openimages --work work_weapons
.venv\Scripts\python.exe -I $T\lookalikes.py helmet --helmet-manifest work\manifests\helmet.jsonl --work work_weapons --v1 runs\weapons_v1\weights\best.pt
.venv\Scripts\python.exe -I $T\autolabel.py infer --work work_weapons --teachers teachers --profile weapons
.venv\Scripts\python.exe -I $T\autolabel.py merge --work work_weapons --profile weapons
.venv\Scripts\python.exe -I $T\build_dataset.py --work work_weapons --out dataset_weapons_v2 --classes gun,knife,phone
.venv\Scripts\python.exe -I $T\train.py train --data dataset_weapons_v2\data.yaml --base runs\weapons_v1\weights\best.pt --project runs --name weapons_v2 --epochs 20
```

**weapons_v2b** (2026-12-21) is v2 trained on for 15 more epochs (`C:\X2\screening_train\reports\BENCHMARK_weapons_v2.md`,
`EVAL` and `defects_v2b`). Three changes went in:
- **Wallets.** The Haris set keeps every wallet picture ("monedero") in val and test, none in train. `adjust_dataset.py`
  moves the 258 val wallets to train.
- **More look-alikes.** `lookalikes.py oi --name oi_lookalike3` adds wind and string instruments, handbags, pens,
  microphones and cameras.
- **Knives weigh double.** Every train picture with a knife is there twice.

**weapons_v3** (2026-12-21) is v2b trained on for 15 more epochs, aimed at v2b's defects: small guns on CCTV, big
close-up knives and knives cutting food. `v3_sources.py` adds two sources:
- **Mock Attack** (CC BY-NC: **not for commercial use**). Cam5 and Cam7 go to train; Cam1 is a test camera no model
  has seen. The Haris test split already holds 29 of its frames, so `eval_v3` leaves those 29 out.
- **COCO 2017 knives.** Only pictures whose licence allows commercial use: a knife held by a person, or a big knife.
  val2017 becomes a small test.

The Monash Guns Dataset (Google Drive file gone, 404) and ACF (GitHub repository gone) could not be fetched.

```powershell
.venv\Scripts\python.exe -I $T\lookalikes.py oi --name oi_lookalike3 --oi-dir downloads\openimages --work work_weapons
.venv\Scripts\python.exe -I $T\v3_sources.py coco --ann downloads\weapons\coco\annotations_trainval2017.zip --work work_weapons
.venv\Scripts\python.exe -I $T\v3_sources.py mock --zip downloads\weapons\mock_attack\weapons_images_2fps.zip --work work_weapons --test-dir dataset_weapons_v2 --same-photo -1
.venv\Scripts\python.exe -I $T\autolabel.py infer --work work_weapons --teachers teachers --profile weapons
.venv\Scripts\python.exe -I $T\autolabel.py merge --work work_weapons --profile weapons
.venv\Scripts\python.exe -I $T\build_dataset.py --work work_weapons --out dataset_weapons_v3 --classes gun,knife,phone
.venv\Scripts\python.exe -I $T\adjust_dataset.py --dataset dataset_weapons_v3 --val-to-train "ds_5__monedero*" --clear-moved --clear-source oi_lookalike3 --repeat knife=2
.venv\Scripts\python.exe -I $T\train.py train --data dataset_weapons_v3\data.yaml --base runs\detect\runs\weapons_v2b\weights\best.pt --project runs --name weapons_v3 --epochs 15
```

**In the console since 2026-12-22: weapons_v3** (`runs\detect\runs\weapons_v3\onnx\weapons.onnx`, copied to
`data\models\screening\weapons.onnx`). v1 and v0 are kept beside it as `weapons_v1.onnx` and `weapons_v0.onnx`: copy
one over `weapons.onnx` to go back, then restart screening.

`train.py export --name weapons.onnx` puts the weapon model next to `screening.onnx`. `compare_weapons.py` scores models side by side (`--extra`
adds columns; `--field-only` just draws the sheet), `sweep_threshold.py` shows what each alarm score finds and how
often it rings for nothing, and `try_stills.py` runs the console's own screening (with the weapon model) on still
pictures and draws a sheet. `eval_console.py` scores the console as installed (the ONNX files, `TierEngine`, the
rules) on whole test splits: each class at the console's own score, tiers from the labels vs tiers on screen, pictures
that ring red with and without a weapon, speed per frame, and sheets of the wrong pictures. Run it with the console's
Python:

```powershell
.venv\Scripts\python.exe -I tools\screening\eval_console.py --attire C:\X2\screening_train\dataset --weapons C:\X2\screening_train\dataset_weapons_v1 --out C:\X2\screening_train\reports\eval_console
```

Last full run (2026-12-21, `C:\X2\screening_train\reports\EVAL_2026-12-21.md`):
- A frame takes 106 ms (9.5 fps possible; the console runs 6).
- 83.5% of pictures get the same top tier as their labels.
- Phones never ring.
- Helmets on their own and close-up backs of heads can ring red: 25 of 300 helmet test pictures did. Add them as
  look-alikes in the next weapon model.

**Weapon models compared** (2026-12-21; held-out test pictures, one still = one look: set A = Open Images + Simuletic,
2,079 pictures; set B = Haris, weapons held in a hand, 944 pictures, which v0 never saw. Full tables:
`C:\X2\screening_train\reports\BENCHMARK_weapons_v1.md`; at 0.65: `data\models\screening\weapons_vs_d1_best.json`):

| | D1 `best.pt` (red at 0.65) | v0 (0.65) | **v1** (gun 0.65, knife 0.45; v3 is in the console now) |
|---|---|---|---|
| knives found, set B (201, in a hand) | 43% | 15% | **81%** |
| knives found, set A (188) | 7% | 73% | **74%** |
| guns found, set B (440) / set A (337) | 49% / 37% | 29% / **78%** | **50%** / 76% |
| pictures with no weapon that rang, set A (1,640) / set B (367) | 18.4% / 15.8% | **2.9% / 2.5%** | 4.6% / 3.8% |
| field knives that rang (4, incl. one carving a duck) | 0 | 2 | **4** |
| the D1's own false alarm (phone in hand, 2026-11-09) | gun 0.86 | no alarm (0.42) | no alarm (0.29) |

v1 scores knives lower than v0 did, so the console's default red score for a knife is **0.45** (a gun stays at the
D1's 0.65): at 0.45 v1 finds 81% / 74% of the knives (sets B / A) and calls 2.2% / 1.0% of pictures with no weapon
"knife"; at 0.65 it would find only 66% / 62%. The console's 3-looks-of-5 rule comes on top of that. Test scores of v1
alone (mAP50, sets A + B): gun 0.80, knife 0.85, phone 0.85.

| Weapon source | Used for | Licence |
|---|---|---|
| Open Images V7 (as above) | gun (handgun, rifle, shotgun), knife (knife, kitchen knife, dagger), phone, and look-alike pictures | CC BY 4.0 / CC BY 2.0 |
| [Turki-Alshuaibi/haris-weapon-detection-dataset-curated](https://huggingface.co/datasets/Turki-Alshuaibi/haris-weapon-detection-dataset-curated) | gun, knife; UCF-Crime frames without weapons | CC BY 4.0 |
| [Simuletic/cctv-weapon-dataset](https://huggingface.co/datasets/Simuletic/cctv-weapon-dataset), [cctv-knife-detection-dataset](https://huggingface.co/datasets/Simuletic/cctv-knife-detection-dataset) | synthetic CCTV gun / knife | CC BY 4.0 |
| Simuletic ATM robbery, rifles vs umbrellas, handgun vs bag of chips (free samples) | synthetic CCTV at ATMs; umbrellas and chip bags as look-alikes | **CC BY-NC 4.0: non-commercial** |

## Sources and licences

| Source | Used for | Licence |
|---|---|---|
| [Open Images V7](https://storage.googleapis.com/openimages/web/index.html) (train/validation/test boxes, CVDF bucket) | sunglasses, glasses, hat (+fedora, cowboy hat, sun hat, sombrero), helmet (+bicycle, football) | boxes CC BY 4.0 (Google); pictures CC BY 2.0 by their Flickr authors — list in `work\attribution\openimages.csv` |
| [hmnshudhmn24/face-mask-detection](https://huggingface.co/datasets/hmnshudhmn24/face-mask-detection) (= Kaggle andrewmvd "Face Mask Detection") | face_mask | CC0 (Kaggle original) |
| [najlatsabita/face-mask-detection](https://huggingface.co/datasets/najlatsabita/face-mask-detection) | face_mask (only its pictures with a mask box: its "no_mask" labels are per video and often wrong) | CC BY 4.0 |
| [DeBoniz/helmet-detection-dataset](https://huggingface.co/datasets/DeBoniz/helmet-detection-dataset) | helmet (riders, cyclists, workers) | CC BY 4.0 |
| [mlnomad/imnet1k_ski_mask](https://huggingface.co/datasets/mlnomad/imnet1k_ski_mask) (ImageNet-1k "ski mask") | balaclava | **ImageNet terms: non-commercial research only** — replace with your own pictures before any commercial use |

Teachers (they only label training pictures; none of them runs in the console):
Ultralytics YOLO11x (COCO) for person, Ultralytics YOLOv8x-oiv7 for sunglasses/glasses/hat/helmet, and
[IDEA-Research/grounding-dino-base](https://huggingface.co/IDEA-Research/grounding-dino-base) (Apache-2.0, open
vocabulary) for balaclava and for face masks in the helmet pictures.

The model is an Ultralytics YOLO26s fine-tune: Ultralytics is AGPL-3.0 — check its licence (or an Ultralytics
Enterprise licence) before commercial or network deployment.

## Results — `screening_v1` (2026-12-21)

YOLO26s, 60 epochs, 640 px, 12,960 training pictures; scored on the 2,972 held-out test pictures:

| Class | Precision | Recall | mAP50 | mAP50-95 | Test boxes |
|---|---|---|---|---|---|
| person | 0.91 | 0.85 | 0.94 | 0.81 | 7,088 |
| sunglasses | 0.64 | 0.65 | 0.59 | 0.35 | 360 |
| glasses | 0.88 | 0.67 | 0.77 | 0.45 | 700 |
| hat | 0.85 | 0.74 | 0.82 | 0.67 | 909 |
| helmet | 0.91 | 0.72 | 0.84 | 0.57 | 2,350 |
| face_mask | 0.95 | 0.94 | 0.98 | 0.72 | 346 |
| balaclava | 0.66 | 0.81 | 0.75 | 0.67 | 85 |
| **all** | 0.83 | 0.77 | 0.81 | 0.60 | |

- In the console: about 47 ms per 960-px picture on this PC's CPU (onnxruntime, 4 threads); screening runs 6 a second.
- 26 held-out still pictures through the console's own code (`Screening.analyse_frame`): every tier right except one
  cyclist whose aero helmet was missed. Sunglasses are the weakest class (many small, far-away faces in Open Images).
- `python -I watch_training.py <runs\screening_v1>` shows a run epoch by epoch while it trains.

## Limits — measure before trusting it

- Trained on public photos (eye level, mostly daylight, mostly not Thai). The D1's camera sits low and looks up, and a
  bank lobby has its own light: **capture D1 pictures there, label them, and fine-tune again** (the same scripts take
  another source).
- Balaclava pictures are few (≈1,350, ImageNet) and boxed by a teacher; clear glasses vs sunglasses and caps vs
  helmets are the usual mix-ups. Scores per class are in `screening_test_metrics.json` next to the model.
- The D1's weapon model (red) is the user's own `best.pt` and is not retrained here; its one logged event on
  2026-11-09 was a false alarm (a phone in a hand).
