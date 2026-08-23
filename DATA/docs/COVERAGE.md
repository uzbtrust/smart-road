# Qamrov: kadr aslida yo'lning qancha qismini o'lchaydi

O'lchov sanasi: 2026-avgust. Manba: `yangizamon_2026-08-03_fwd_pass2` (1 810 m,
286 kadr, 23 km/soat). Kod: `smartroad/survey/sections.py`.

---

## 1. `far_m` — so'rov, natija emas

Ilovada "Measure out to (m)" slayderi 15.0 da turadi. Lekin detektor faqat ROI
ichini qidiradi va osmon kesimi (`sky cut-off`, standarti 0.45) ROI ning
yuqori chegarasini gorizontdan ancha pastga tushiradi.

O'lchangan haqiqiy tasma:

| Kadr o'lchami | Osmon kesimi | So'ralgan | **Haqiqiy tasma** |
|---|---|---|---|
| 1280×720 (video rejimi) | 0.45 | 3–15 m | **3.0–6.8 m** |
| 1920×1080 | 0.45 | 3–15 m | **3.0–6.8 m** |
| 1024×352 (Tehran namunasi) | 0.45 | 3–15 m | 3.8–11.1 m |

Ya'ni 16:9 yozuvda 6.8 metrdan naridagi asfalt umuman qidirilmaydi. Qolgani
`_box_ground_area_m2` dagi qator qirqishida jimgina tushib qoladi.

`effective_band(camera, roi, near_m, far_m)` shu haqiqiy tasmani qaytaradi.
Har qanday qamrov hisobi nominal `far_m` dan emas, shundan boshlanishi kerak.

---

## 2. Natija: HANDOFF §4.3 ning farazi teskari chiqdi

§4.3 kadrlar ustma-ust tushadi va yoriq ikki marta sanaladi deb hisoblagan.
Bu 3–12 m chuqurlikdagi tasma uchun to'g'ri bo'lardi. Haqiqiy tasma esa
**3.83 m**, kadrlar orasi **6.34 m**:

| Tasma | Qamrov | O'lchangan | Ko'rilmagan |
|---|---|---|---|
| Nominal 3–15 m | 100.0 % | 1 819 m | 0 m |
| **Haqiqiy 3–6.8 m** | **44.8 %** | 811 m | **1 000 m** |

Bu yozuvda asosiy muammo ortiqcha sanash emas — **ko'chaning yarmidan ko'pi
qidiruv tasmasiga tushmagan**. Ustma-ustlik faqat mashina sekinlashgan
joylarda bor (286 kadrdan 87 tasi qirqildi, 4 tasi butunlay tashlandi).

⚠️ Shuning uchun bo'lak darajasidagi har qanday zichlik qamrov ulushi bilan
birga aytilishi shart. `Section.coverage_fraction` aynan shuning uchun bor.

---

## 3. To'liq qamrovga uch yo'l

**A. Osmon kesimini pasaytirish** — bepul, qo'shimcha hisob talab qilmaydi:

| Osmon kesimi | Tasma | Qamrov |
|---|---|---|
| 0.45 | 3.0–6.8 m | 44.8 % |
| 0.35 | 3.0–10.4 m | 81.3 % |
| 0.25 | 3.0–15.0 m | 100 % |

**B. Tez-tez namuna olish** — vaqt bo'yicha, hisob narxi oshadi:

| Interval | Kadrlar | Qamrov |
|---|---|---|
| 1.0 s | 286 | 44.8 % |
| 0.5 s | 573 | 83.9 % |
| 0.35 s | 818 | 100 % |

**C. Masofa bo'yicha namuna olish** — `locate_frames(every_m=...)`:

| Qadam | Kadrlar | Qamrov | Ko'rilmagan | Eng katta bo'shliq |
|---|---|---|---|---|
| **3.83 m** | **491** | **100.0 %** | **0.0 m** | **0.00 m** |

---

## 4. Nima uchun C varianti to'g'ri

Vaqt bo'yicha namuna olish **ikki tomondan ham** noto'g'ri. Yangizamonda bir
soniya 6.3 m, tasma esa atigi 3.83 m — har ikki kadr orasida 2.5 m yo'l
ko'rilmaydi. Ayni paytda mashina chorrahalarda deyarli to'xtaganda o'sha bir
soniya bir necha santimetr beradi: 286 kadrdan **87 tasi qirqildi, 4 tasi
butunlay tashlandi** — hisoblangan, keyin uloqtirilgan ish.

Kadr o'lchaydigan tasma chuqurligi — bu **masofa, davomiylik emas**. Shuning
uchun to'g'ri qadam ham masofa bo'lishi kerak. Natija: 0.35 s ga nisbatan
**41 % kamroq kadr** (491 va 818), qamrov esa qat'iy yaxshiroq — bo'shliq
umuman yo'q.

`spacing_for_coverage(camera, roi, near_m, far_m)` shu qadamni geometriyadan
o'zi hisoblab beradi, taxmin qilish shart emas:

```bash
python tools/section_baseline.py --every-m
```

A varianti bepul, lekin **bepulligi aldamchi**: osmon kesimini pasaytirish
detektorni kadrning yuqori qismida ishlashga majbur qiladi, u yerda 10 mm
yoriq 9 m da 2 pikseldan kam bo'ladi. 15 m dagi "aniqlash" geometrik jihatdan
qamrovga kiradi, o'lchov sifatida esa ishonchsiz.

---

## 5. Qamrov tuzatildi, aniqlik tuzatilmadi

2026-08-24 da to'liq qamrov bilan qayta o'lchandi
(`reports/baselines/2026-08_fullcoverage.json`):

| | Oldin (44.8 %) | Keyin (100 %) |
|---|---|---|
| Kadrlar | 286 | 491 |
| Bo'lak maydoni | ~1 000 m² | ~2 285 m² |
| Aniqlanishlar | 631 | 866 |
| **Qo'l o'lchoviga farq** | **+23.6** | **+25.0** |
| `block_crack` | 2 | **0** |

⚠️ **Qamrovni tuzatish aniqlikni tuzatmadi — farq bir oz kattalashdi.**

Bu muhim natija. Ilgari S6 bo'lagi 65.2 ko'rsatgan edi, endi 82.3 (+17.1):
eski 44.8 % qamrov tasodifan yomon uchastkani ushlagan ekan. Ya'ni eski
raqamlar shunchaki noto'g'ri emas, **beqaror** ham edi — o'lchov yo'lning
qaysi yarmiga tushganiga bog'liq edi.

Endi butun ko'cha o'lchanadi va farqning sababi bittagina qoldi: **model**.
491 kadrda bloksimon yoriq **nol marta** topildi, professorning qo'l
o'lchovida esa u CDL ning 46 % i. Qolgan +25 punkt shundan va jiddiylikni
taxmin qilishdan kelib chiqadi — namuna olishdan emas.
