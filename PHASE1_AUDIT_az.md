# SmartFive V25 – Faza 1: V24 kod auditi (fayllar dəyişdirilməyib)

Yoxlanılan: `smartfive24/` (config, engine, signals, strategies, shadow), `research/` (backtest_v23.py, test_strategies_v24.py, RULES_V24.md), `tests/test_v24_engine.py`, README_az.md, V24_HESABAT_az.md. Cəmi ≈510 sətir kod.

## Siqnalın yolu
- **Research:** 1m parquet → `strategies.generate()` (S0–S7, N) → `test_strategies_v24.replay()` → `Engine.on_candidates()` → `Position.on_minute()` (funding daxil) → `Engine.on_result()`.
- **Shadow:** REST klines 1h + `openInterestHist` → `signals.features()` (**yalnız S0**) → `Engine` → `Position` (**funding yoxdur**) → state.json / journal.jsonl.
- **Nəticə:** research və shadow eyni siqnal kodundan istifadə etmir.

## 5 məlum problemin yoxlanışı
| # | İddia | Nəticə | Sübut |
|---|---|---|---|
| 1 | Shadow-da funding yoxdur | **TƏSDİQ** | `shadow.py:62` `Position(o, cfg)` funding vermir → `fund_bps` həmişə 0; funding heç endirilmir |
| 2 | S5 shadow-a qoşulmayıb | **TƏSDİQ (daha geniş)** | shadow yalnız `signals.features` (S0) işlədir; S1–S7 heç biri yoxdur. Hesabat "S0/S5 shadow-da izlənsin" deyir – kod bunu etmir |
| 3 | USDC OI endpoint yoxlanmayıb | **TƏSDİQ** | data.binance.vision-da 5 USDC simvol üçün 5m metrics faylları var (tarixi data mövcuddur). Canlı `/futures/data/openInterestHist` USDC üçün yoxlanmayıb (bu mühitdən Binance API bloklu). Endpoint yalnız son ≈30 günü verir – shadow 29 gün çəkir, z(500 saat) üçün ≈21 gün lazımdır, kifayət edir, amma sərhəddədir |
| 4 | README funding-ə zidd | **TƏSDİQ** | README:32 "Funding … replay-də yoxdur" deyir; V24 research replay funding hesablayır. Üstəlik köhnə `research/backtest_v23.py` funding-siz qalıb → iki fərqli backtester, fərqli nəticə |
| 5 | 23 test mənalıdırmı | **Qismən** | 19-u real davranışı yoxlayır (doluş, stop-first, gap, ölçü, limitlər, funding, yuvarlaqlaşdırma). Zəif: `test_live_disabled_by_default` (yalnız default dəyər); restart testi yalnız Engine səviyyəsindədir, shadow-un state bərpası test olunmayıb; funding testi yalnız LONG; look-ahead testi yalnız S0 xüsusiyyətlərini yoxlayır – `known_swings`, S1–S7, S6 scan üçün **heç bir test yoxdur**; shadow.py üçün 0 test |

## Əlavə tapdığım xətalar (öz kodumda)
1. **Shadow restart-da stop/TP buraxıla bilər:** açıq mövqedə yalnız son 10 dəqiqəlik 1m bar çəkilir; bot >10 dəq. dayanıbsa aradakı dəqiqələr heç vaxt emal olunmur.
2. **`--selftest` sonsuz dövrə:** xəta olarsa `try/except` onu jurnala yazır və dövrə davam edir – selftest heç vaxt "uğursuz" demir.
3. **Missing data səssizdir:** OI NaN olarsa z=NaN → siqnal sadəcə yoxdur, rədd səbəbi yazılmır (zero-ya çevrilmir, amma log da yoxdur).
4. **Vaxt çıxışı stopdan əvvəl yoxlanır** (`Position`): 1440-cı dəqiqədə stop vurulubsa nəticə close ilə hesablanır – kiçik optimistik xəta.
5. **Doluş dəqiqəsində funding hesablanmır** (settlement həmin dəqiqəyə düşərsə) – kiçik.
6. **Partial fill modelləşdirilmir:** limit ya tam dolur, ya heç.
7. **Lot addımları təxminidir** (SOL=1.0 kimi) – USDC kontraktları üçün exchangeInfo-dan təsdiqlənməyib.
8. **Duplikat məntiq:** `backtest_v23.py` və `test_strategies_v24.replay` – iki replay; köhnəsi silinməli və ya birləşdirilməlidir.
9. **Kill-switch** `use_limits=False` replay-də hesablanır, amma nəticəyə təsir etmir; hesabatda bu açıq yazılmayıb.
10. **Leverage/likvidasiya** heç yerdə hesablanmır (cross, notional ≈300–400, 500 USDC hesabda likvidasiya uzaqdır, amma test yoxdur).

## Sənəd ↔ kod uyğunsuzluqları
- Hesabat: "Restart düzəldi (test var)" → yalnız Engine; shadow restart yolunda xəta (#1) qalır.
- Hesabat: "S0 və S5 shadow-da izlənsin" → shadow S5-i bilmir.
- README: V23 cədvəli və "funding yoxdur" köhnədir.

## Look-ahead qiymətləndirməsi (kod oxunuşu)
- 1h bar yalnız tam (60 dəq.) olduqda, `avail = bar sonu`; rolling statistikalar `shift(1)` ilə – düzgün.
- Swing: pivot `p` yalnız `p+3` barında bilinir – düzgün, amma test yoxdur.
- OI: `create_time + 300 s` gecikmə fərziyyədir (real gecikmə bilinmir).
- S6: qərar 1m bar bağlananda, giriş növbəti dəqiqədən – düzgün.

## Faza 2-dən əvvəl qərar
V24-ün strategiya nəticələri (0/8) xərc və funding daxil olmaqla etibarlıdır – yuxarıdakı xətalar research nəticəsini əhəmiyyətli dəyişmir (#4 və #5 kiçik, #6 nəticəni pisləşdirər). Əsas xətalar shadow-dadır.
