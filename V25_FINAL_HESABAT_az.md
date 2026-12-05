# SmartFive V25 – yekun hesabat (Faza 4–8)
Əvvəlki fazalar: `PHASE1_AUDIT_az.md`, `V25_FAZA2_3_az.md`. Dəyişikliklər: `CHANGELOG.md`.

## Faza 4 – yeni strategiyalar (qaydalar test ƏVVƏLİ `research/RULES_V25.md`-də)
İstənilən A–H ailələrinin çoxu artıq S0–S7 ilə test olunub (A=S3, B=S1/S2, C=S4, E=S7, F=S6). Yeni: **Q1** (15 dəq. sərhəd order imbalance – arXiv 2607.09426, 1m proxy), **G1** (VWAP + həcm + momentum), **D1** (OI/qiymət divergensiyası). **H (hibrid)** qurulmadı – qaydaya görə yalnız qapıdan keçən komponentlərdən qurula bilərdi, keçən yoxdur.

## Faza 5 – elmi yoxlama (xərc, slippage, funding, lot, likvidasiya daxil; bootstrap 95% CI)
| Str. | Dev R [95% CI] | Holdout R [95% CI] | 2022-23 R | Müsbət rüblər | Qərar |
|---|---|---|---|---|---|
| S0 OI+trend | +0,02 [−0,10; +0,14] | +0,11 [−0,02; +0,23] | +0,05 | 13/20 | sübutsuz – shadow |
| S1 BOS | −0,07 | +0,06 | −0,07 | 8/20 | RƏDD |
| S2 CHoCH | +0,02 | −0,05 | −0,03 | 11/20 | RƏDD |
| S3 Sweep | −0,15 [−0,29; −0,01] | +0,05 | +0,04 | 9/20 | sübutsuz – shadow |
| S4 CVD | −0,09 | −0,20 [−0,34; −0,04] | −0,14 | 5/20 | RƏDD |
| S5 OI+funding | −0,03 | +0,07 | +0,09 | 12/20 | sübutsuz – shadow |
| S6 5m+1m | −0,10 [−0,18; −0,03] | −0,14 [−0,22; −0,06] | −0,15 | 2/20 | RƏDD |
| S7 Rejim | −0,08 | +0,15 [+0,02; +0,29] | +0,03 | 10/20 | sübutsuz – shadow |
| Q1 15-dəq. imbalance | −0,12 [−0,20; −0,03] | −0,02 | 0,00 | 10/20 | RƏDD |
| G1 VWAP | +0,02 | +0,04 | −0,06 | 10/20 | RƏDD (müstəqil dövr mənfi) |
| D1 OI divergensiya | −0,02 | −0,06 | −0,09 | 5/20 | RƏDD |
| Təsadüfi giriş | −0,06 | +0,01 | −0,06 | 7/20 | – |
**0/11 qapıdan keçdi** (BH 11 strategiya üzrə). Sübut olunmuş kənar YOXDUR.

**Rejim bölgüsü (təsvir üçün, seçim üçün deyil):** S0 və S5 ən yaxşı **ayı (bear)** bazarında: +0,17R və +0,15R (n≈215–236); bull/sideways-də ≈0. Bu, bir yoxlamadan sonra tapılan nümunədir – yeni hipotez kimi gələcək datada test edilməlidir, indi istifadə etmək data-snooping olardı.
**İcra həssaslığı:** limit doluşu 2 bps keçid tələb edəndə S0 holdout +0,11 → +0,06R; çıxış slippage 4 bps-də dev ≈ 0. Kənar (əgər varsa) icra xərcinə qarşı çox kövrəkdir.

## Faza 6 – shadow
- Default: S0, S3, S5, S7 (ayrı virtual hesablar). D1 dəstəklənir; Q1/G1 yalnız research (rədd edilib; shadow onları açıq xəta ilə qəbul etmir).
- Hər siqnal, rədd səbəbi, order, trade, funding, restart jurnala yazılır; status.json-da realized/unrealized PnL.
- 48 saatlıq tam inteqrasiya testi (real strategiya kodu, saxta birja): xətasız, siqnallar yaranır, hər order öz siqnalından sonra gəlir.

## Faza 7–8 – yenidən yoxlama və tapılan səhvlər (düzəldildi)
1. **Boş (vacuous) testlər:** S1, S3, G1 look-ahead testləri və canlı-paritet testi əslində heç bir hadisə yoxlamırdı. İndi hər test hadisə gördüyünü təsdiqləyir; S3 üçün deterministik test, paritet 150 saat boyunca.
2. **Restart-dan sonra status 0 əməliyyat göstərirdi** – tarixçə jurnaldan bərpa olunur.
3. **premiumIndex girişdə uğursuz olsa funding heç hesablanmırdı** – indi cədvəl bilinmədən mövqe irəli aparılmır.
4. **Fallback zamanı xəta bütün addımı kəsə bilərdi** – tutulur.
5. Q1 boş nəticədə sütunsuz cədvəl qaytarırdı – düzəldi.
**Testlər: 38/38 keçir.**

## Qəbul meyarları
| Meyar | Status |
|---|---|
| Bütün testlər keçir | ✅ 38/38 |
| Shadow başlayır və işləyir | ⚠️ yalnız saxta birja ilə (48 saat inteqrasiya). Canlı Binance-də işlədilməyib – bu mühitdən API bloklu. VPS-də `--selftest` lazımdır |
| Hər aktiv strategiya siqnal yaradır və yazır | ✅ (test) |
| Funding və komissiya hesablanır | ✅ |
| Look-ahead aşkarlanmadı | ✅ 11 strategiyanın hamısı (hadisəli testlərlə) |
| Restart bərpası | ✅ (dublikatsız, catch-up, tarixçə) |
| Risk nəzarəti | ✅ |
| Çatışmayan data ticarət yaratmır | ✅ |
| Real ticarət bağlıdır | ✅ (config validate) |
**Layihə "tam" sayılmır:** canlı shadow yoxlanışı VPS-də edilməlidir və ən əsası – **heç bir strategiyanın statistik kənarı sübut olunmayıb.**

## Həll olunmayan məhdudiyyətlər
- Canlı endpoint-lər (USDC OI, lot addımları) – selftest ilə VPS-də.
- Partial fill/queue mövqeyi modelləşdirilmir (yalnız 2 bps həssaslıq testi).
- WebSocket yox (REST polling 5 s).
- Q1 1m proxy-dir; paperdəki 10 saniyəlik ölçü aggTrades tələb edir (USDC üçün data var, həcm böyükdür).
- Research-də gündəlik/həftəlik limitlər nəticəyə tətbiq olunmur (strategiyanın xalis siqnalı ölçülür).

## Tövsiyə
1. Real pul YOX. 2. VPS: `--selftest`, sonra shadow 8+ həftə (S0/S3/S5/S7). 3. Yeni hipotez "S0/S5 yalnız bear rejimində" – yalnız 2026-12-dən sonrakı forward data ilə qiymətləndirilə bilər.

## V24 → V25 keçid və geri qaytarma
Yeni qovluq `/opt/sf25`; V24 state ilə uyğun deyil (yeni state). Geri: V25 prosesini dayandırın, V24 qovluğu dəyişməyib.
