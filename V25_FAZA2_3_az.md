# SmartFive V25 – Faza 2 (araşdırma) və Faza 3 (düzəlişlər)

## Faza 2 – nə öyrənildi (mənbələr aşağıda)
**Binance rəsmi sənədləri (USDⓈ-M, `fapi.binance.com`):**
- `/futures/data/openInterestHist`: yalnız **son 1 ay**, `timestamp` = periodun **sonu**, ticarət olmayan periodlar buraxılır (doldurulmur). 1000 sorğu / 5 dəq. → V25 bunu nəzərə alır.
- `/fapi/v1/aggTrades`: REST ilə yalnız **son 48 saat**; tarixi tick data yalnız data.binance.vision-dan (USDC üçün aggTrades və bookDepth faylları mövcuddur – yoxladım).
- `/fapi/v1/fundingRate`: tarixçə (limit 1000), `/fapi/v1/premiumIndex`: `lastFundingRate`, `nextFundingTime`. SOL-da funding intervalı 8/4/2 saat olub → V25 settlement vaxtını sabit 8 saat qəbul etmir, real qeydlərdən götürür.
- Klines: 12 sahə, taker buy həcmi daxil (S4 CVD proxy üçün kifayətdir).
**Elmi tapıntılar:**
- Order flow imbalance real, amma **saniyələr** miqyasında proqnoz verir; effekt kiçikdir, maker əmrlərdə doluş ehtimalı ilə sonrakı gəlir mənfi korrelyasiyalıdır (adverse selection), taker üçün əsas maneə komissiyadır (arXiv 2502.18625). Bizim 1h/1m strategiyalarına birbaşa tətbiq olunmur.
- Yeni namizəd: kripto fyuçerslərdə **15 dəqiqəlik sərhədlərdəki** order imbalance sonrakı bir neçə saatın gəlirini proqnozlaşdırır (arXiv 2607.09426). aggTrades tələb edir – Faza 4-də ayrıca test üçün qeyd edildi.
- Saat/gün effektləri: davamlı deyil (Baur və b., 2019).

## Faza 3 – düzəlişlər (ətraflı: CHANGELOG.md)
| V24 problemi | V25 |
|---|---|
| Shadow-da funding yox | Real settlement vaxtlarında funding; qeyd gecikərsə 15 dəq. gözləyir, sonra premiumIndex fallback (jurnala yazılır); heç vaxt 0 qəbul edilmir |
| Shadow yalnız S0 | Research ilə **eyni `core()`**; hər strategiya ayrıca virtual hesab və jurnal |
| >10 dəq. dayanmada stop/TP itirilir | Son emal olunan dəqiqədən catch-up (test: 3 saat offline, stop düzgün dəqiqədə) |
| Selftest sonsuz dövrə | Hər simvol/endpoint PASS/FAIL, xəta olarsa exit 1 |
| Missing data səssiz | `data_missing:<oi/funding/h1_stale/...>` – strategiya o bar üçün dayanır |
| Vaxt çıxışı stopdan əvvəl | Stop/TP əvvəl yoxlanır |
| İki backtester | Bir ortaq replay |
| README funding-ə zidd | Yeniləndi |

**Testlər: 30/30 keçir.** Hər testdə konkret rəqəm/vəziyyət/səbəb yoxlanır. Ən vacibləri: hər 8 strategiya üçün look-ahead (gələcək data əlavə ediləndə keçmiş qərarlar dəyişmir), shadow-un 1000 saatlıq pəncərəsi ilə tam tarixçənin eyni qərar verməsi, restart-da dublikat əmr olmaması.

## Nəticələrin yenidən hesablanması (V25 mühərriki, bootstrap 95% CI)
| Str. | Dev R [95% CI] | Holdout R [95% CI] | 2022-23 R | Qərar |
|---|---|---|---|---|
| S0 OI+trend | +0,02 [−0,10; +0,14] | +0,11 [−0,02; +0,23] | +0,05 | sübutsuz, shadow-da izlə |
| S1 BOS | −0,07 | +0,06 | −0,07 | **RƏDD** |
| S2 CHoCH | +0,02 | −0,05 | −0,03 | **RƏDD** |
| S3 Sweep | −0,15 [−0,29; −0,01] | +0,05 | +0,04 | sübutsuz, shadow-da izlə |
| S4 CVD | −0,09 | −0,20 [−0,34; −0,04] | −0,14 | **RƏDD** |
| S5 OI+funding | −0,03 | +0,07 | +0,09 | sübutsuz, shadow-da izlə |
| S6 5m+1m | −0,10 [−0,18; −0,03] | −0,14 [−0,22; −0,06] | −0,15 [−0,21; −0,08] | **RƏDD** (hər dövrdə aydın mənfi) |
| S7 Rejim | −0,08 | +0,15 [+0,02; +0,29] | +0,03 | sübutsuz – yalnız holdout müsbət |
**0/8 qapıdan keçdi.** Düzəlişlər nəticələri praktik olaraq dəyişmədi (V24 research-i artıq funding-li idi). Shadow default: S0, S3, S5, S7.

## Həll olunmayan (dürüst)
1. **Shadow canlı Binance ilə işlədilməyib** – bu mühitdən API bloklu; yalnız saxta exchange ilə test olunub. VPS-də ilk addım: `python -m smartfive25.shadow --selftest`.
2. USDC simvollarının `openInterestHist` dəstəyi və lot addımları (SOL=1.0 kimi) canlı təsdiqlənməyib – selftest bunu yoxlayır və config ilə müqayisə çap edir.
3. Partial fill modelləşdirilmir (1m data ilə mümkün deyil); limit yalnız qiymət keçəndə tam dolur.
4. WebSocket yoxdur – REST polling (5 s) + retry; gecikmə ~5–15 s.
5. Rejim üzrə (bull/bear/range) bölgü və walk-forward hələ hesabatda yoxdur – Faza 5-də.
6. Real icra qatı yoxdur (qəsdən; `live_enabled` validate ilə bloklanır).

## Mənbələr
- Binance Open Interest Statistics: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Open-Interest-Statistics
- Binance Funding Rate History: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History
- Binance Market Data (aggTrades, klines, depth): https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Compressed-Aggregate-Trades-List
- Binance Mark Price: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Mark-Price
- Albers et al., order book mechanics on Binance BTC perpetual: https://arxiv.org/html/2502.18625v1
- The Quarter-Hour Effect in crypto futures: https://arxiv.org/pdf/2607.09426
- Bieganowski, Explainable Patterns in Crypto Microstructure: https://arxiv.org/html/2602.00776v1
- Baur et al., Bitcoin time-of-day effects: https://econpapers.repec.org/RePEc:eee:finlet:v:31:y:2019:i:c:p:78-92
