# Nega avtomatik PCI professorning bahosidan yuqori chiqadi

2026-08-05. Professor kamera balandliklarini o'lchab berdi va avtomatik PCI
kutilgandan baland chiqayotganini aytdi. Quyida — taxmin emas, o'lchov.

---

## 1. Kamera balandligi tuzatildi

Professor bergan raqamlar (Ford old g'ildiragi o'qiga nisbatan):

| | Asfaltgacha | O'qqacha (gorizontal) |
|---|---:|---:|
| Ford mobil laboratoriya kamerasi | **285 sm** | 130 sm |
| Telefon kamerasi | **170 sm** | 40 sm |
| O'q balandligi | 45 sm | — |

Videolarni telefon olgan, ya'ni **h = 1.70 m**. Ilgari 1.95 m ishlatilardi.

### Eski qiymat qayerdan kelgan va nega noto'g'ri edi

`SURVEY/.../README.md` da yon masshtab v = 1000 qatorida **2.4 mm/px** deb
o'lchangan. U raqam yo'lak enini **3.5 m** deb faraz qilib chiqarilgan.

Geometriyani teskari yechsak (f₃₅ = 25 mm, gorizont v ≈ 150, pitch 16.30°):

| Balandlik | Yon masshtab | Shu masshtabda yo'lak eni |
|---:|---:|---:|
| 1.70 m | 2.08 mm/px | **3.04 m** |
| 1.95 m | 2.39 mm/px | 3.49 m |

Ya'ni 1.95 m faqat yo'lak 3.5 m bo'lganda to'g'ri bo'lardi. Lentaga ko'ra kamera
1.70 m da, va shunda o'sha piksel eni **3.04 m** ga to'g'ri keladi — O'zbekiston
shahar ko'chalari uchun odatiy en. **Lenta o'lchovi ustun.**

---

## 2. Lekin balandlik PCI ni deyarli o'zgartirmaydi

15 kadrlik Yangizamon klipida:

| Balandlik | O'rtacha PCI | O'lchangan sirt | Umumiy zichlik |
|---:|---:|---:|---:|
| 1.70 m | **80.7** | 28.8 m² | 5.45 % |
| 1.95 m | 81.4 | 40.2 m² | 5.67 % |

Farq **0.7 PCI punkti**. Balandlik xatosi PCI ning yuqori chiqishiga sabab emas.

---

## 3. Haqiqiy sabab — model nuqsonlarni topmayapti

Professor maqolasida qayd etilgan **yetakchi** nuqson zichliklari:

| Bo'lak | Nuqson | Zichlik |
|---|---|---:|
| S11 | bloksimon yoriq L | **35.15 %** |
| S6 | bloksimon yoriq L | 22.39 % |
| S7 | bloksimon yoriq L | 20.11 % |
| S12 | bloksimon yoriq L | 19.60 % |
| S8 | to'rsimon yoriq M | 18.62 % |
| S10 | yamoq L | 11.31 % |
| S1 | bo'ylama/ko'ndalang L | 10.34 % |
| S3 | bo'ylama/ko'ndalang L | 9.40 % |

**O'rtacha 18.4 %** — va bu faqat har bo'lakning *bitta* yetakchi nuqsoni.

Bizning kadrlarda **hamma** nuqson turi qo'shilganda: **5.4 %**.

➜ Model taxminan **3.4 barobar kam** nuqson qayd qiladi. PCI = 100 − CDV
bo'lgani uchun kam nuqson to'g'ridan-to'g'ri yuqori PCI degani.

### Qaysi sinf yo'qolyapti — aniq raqam

15 kadrda jami 38 ta aniqlash:

| Sinf | Topildi |
|---|---:|
| Bo'ylama/ko'ndalang yoriq | 29 |
| Yo'l belgisi / quduq *(baholanmaydi)* | 7 |
| Chuqurcha | 2 |
| Yamoq | 0 |
| Yemirilish | 0 |
| **Bloksimon yoriq** | **0** |

Professor bo'yicha esa bloksimon yoriq:

- umumiy CDL ning **46.33 %**
- 12 bo'lakdan **7 tasida yetakchi nuqson**

**Model o'sha ko'chaning asosiy nuqsonini umuman ko'rmayapti.**

### Nega ko'rmaydi

Datasetda bloksimon yoriq uchun **59 ta train box** bor — 103 968 tadan, ya'ni
**0.06 %**. Validatsiyada 2 ta. Bu sinf o'qitilmagan darajada kam.

Bu `BLOCK_CRACK_GAP.md` da oldindan aniqlangan bo'shliq. Endi u haqiqiy
kadrlarda raqam bilan tasdiqlandi.

---

## 4. Xulosa — professorga aytiladigan gap

PCI yuqori chiqishining sababi standart matematikasi ham, kamera geometriyasi
ham emas. Ikkalasi ham tekshirilgan:

- ASTM dvigateli standartning o'z misolini qaytaradi (nashr etilgan 49 ga qarshi 48.6)
- Kamera balandligi tuzatildi va u PCI ni 0.7 punktga o'zgartiradi

Sabab — **detektor uning ko'chasidagi asosiy nuqsonni ko'rmasligi**. U 18.4 %
bloksimon yoriq qayd qilgan joyda model 0 % ko'radi.

Ya'ni hozirgi avtomatik PCI **optimistik** va shunday deb qabul qilinishi kerak.
Uni to'g'rilash yo'li bitta: **bloksimon yoriq uchun yorliqlangan ma'lumot**.

### Keyingi qadam

`LABEL_TASK/` paketi aynan shu uchun tayyorlangan edi — QOPLAMA rasmlaridan
kesilgan 160 ta parcha, professor sinfini aytadi, box keyin chiziladi. Paket
hakaton bekor bo'lgach o'chirildi, lekin manba rasmlar `DATA/raw/qoplama_tashkent`
da turibdi, ya'ni qayta yig'ish mumkin.

160 ta yangi parcha mavjud 59 ta box ustiga qo'shilsa — taxminan **3.7 barobar**
o'sish. Undan keyin fine-tune qilib, xuddi shu 15 kadrda oldin/keyin o'lchash
kerak.


---

## 5. 2026-08-24 — 4-bo'limdagi xulosa noto'g'ri ekan

Yuqorida "uni to'g'rilash yo'li bitta: bloksimon yoriq" deb yozilgan. **Bu
tekshirilmagan farazga asoslangan edi.** Endi ikkita mustaqil o'lchov bor va
ikkalasi ham unga zid.

### Tajriba 1 — professorning o'z ma'lumotidan bloksimon yoriqni olib tashlash

Agar bloksimon yoriq sababchi bo'lsa, uni professorning jadvalidan olib
tashlaganda uning PCI si bizning raqamimizga yaqinlashishi kerak.

| | S1 | S2 | S3 | S4 | S5 | S6 | **o'rtacha** |
|---|---|---|---|---|---|---|---|
| To'liq | 52.3 | 64.6 | 61.1 | 33.1 | 64.8 | 62.7 | **56.4** |
| Bloksimon yoriqsiz | 52.5 | 66.1 | 63.1 | 42.1 | 68.1 | 64.9 | **59.5** |
| Farq | +0.2 | +1.5 | +2.0 | +9.0 | +3.3 | +2.3 | **+3.1** |

Bizning model: **79.5**.

➜ Bloksimon yoriq 23 punktlik farqning atigi **3.1 punktini** tushuntiradi.

**Nega?** U CDL (deductlarning oddiy yig'indisi) ning 46 % i, lekin PCI
**tuzatilgan** deduct qiymatidan hisoblanadi, u esa eng katta deductlar bilan
belgilanadi. Bloksimon yoriq ko'p bo'lakda eng katta deduct emas — shuning
uchun uni olib tashlash CDV ni deyarli qimirlatmaydi.

### Tajriba 2 — nuqson bo'yicha zichliklarni solishtirish

S1–S6, o'rtacha zichlik (%):

| Nuqson | Professor | Model | Nisbat |
|---|---:|---:|---:|
| Bloksimon yoriq | 13.42 | **0.00** | ∞ |
| Bo'ylama/ko'ndalang | 13.38 | **4.44** | **3.0×** |
| To'rsimon (charchoq) | 6.66 | **0.06** | **111×** |
| Yamoq | 1.80 | 0.06 | 30× |
| Siljish yorig'i | 1.75 | **0.00** | sinf yo'q |

⚠️ Yetishmayotgan zichlikning taqsimoti:

- bloksimon yoriq — **41 %**
- bo'ylama/ko'ndalang — **28 %**
- to'rsimon yoriq — **20 %**
- yamoq va siljish — 11 %

*(Zichliklar nuqson turi ichida solishtiriladi. Turlar bo'ylab yig'indisi
shartli, chunki maydon va uzunlik zichliklari har xil o'lchamda.)*

### Yangi xulosa

Bloksimon yoriq — eng katta yagona yo'qolgan sinf, lekin **yetarli emas**.
Uning yonida:

1. **To'rsimon yoriq 111 barobar kam qayd qilinadi.** Bu hech qayerda
   qayd etilmagan edi va bloksimon yoriqdan kam muammo emas.
2. **Bo'ylama/ko'ndalang yoriq 3 barobar kam.** Bir qismi — qutining
   diagonali egri yoriqning haqiqiy uzunligidan qisqa bo'lishi
   (`from_detections.py` buni allaqachon aytadi).
3. **Siljish yorig'i (slippage) umuman sinf emas** — professor uni 1.75 %
   qayd qilgan.
4. **To'rsimon yoriqning jiddiyligi naqsh bo'yicha baholanadi**, kenglik
   bo'yicha emas — ya'ni `measure/width.py` unga hech qachon yordam bermaydi.
   Buning uchun alohida ish kerak.

Ya'ni "bitta sinfni tuzatsak bo'ldi" degan umid asossiz. Bu — **aniqlash
sifatining umumiy masalasi**, bitta sinfning yo'qligi emas.
