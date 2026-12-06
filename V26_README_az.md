# SmartFive V26 — experimental / paper only

V25 main branch və VPS xidmətini dəyişdirmir. V26 modulları real sifariş göndərmir. 125x yalnız risk modelində yuxarı həddir; faktiki leverage daha aşağı ola bilər.

## Dəyişikliklər
- 1H EMA50/200 əsas istiqaməti; 15m təsdiqlənmiş HH/HL və LH/LL swing strukturu; 5m EMA20/50 və həcm təsdiqi.
- 1m: əvvəlki 20 şamın qırılması, həcm və şam gövdəsi, ayrı sonrakı şamda retest, səviyyənin yenidən itirilməsinin və gec girişin rəddi. 15m swing müqavimət/dəstək məsafəsi.
- Virtual şərti giriş (3 dəq. TTL), gap riski filtri, 15 dəq. maksimum virtual mövqe müddəti, 1.5R xalis hədəf.
- İki mövqe, eyni istiqamətli mövqelərin yığılmaması, kapitalın hər əməliyyatda maksimum 1%-i və 10 USDC yuxarı hədd, məcmu plan riski 2%, 50 USDC net loss halt. Stop real zərərə zəmanət deyil.
- Faktiki maker/taker tariflərini read-only broker vasitəsilə oxumaq mümkündür. Əks halda tarifləri istifadəçi daxil etməlidir. Paper giriş və çıxış taker + fərz edilən slippage ilə modelləşdirilir.
- Read-only Binance audit: marginType, leverage, markPrice, liquidationPrice, mövqelər və açıq sifarişlər. Bu audit start vaxtı snapshot-dır; dinamik hesab monitoru və cross portfolio liquidation simulator deyil.
- Public WebSocket /market/stream mark price 1s, reconnect, stale/queue gap handling. REST signal worker ayrıdır. Market mark price yalnız paper fill proxy-dir, real icra qiyməti deyil.

## İşə salma (ayrı checkout; V25 xidmətinə toxunmayın)
    git clone -b smartfive-v26 https://github.com/Dergah29/Bot.git smartfive-v26
    cd smartfive-v26
    python -m venv .venv
    .venv/bin/pip install -r requirements.txt
    .venv/bin/python -m pytest tests/test_v26.py -q
    .venv/bin/python -m smartfive25.v26_observer --equity 100 --maker 0 --taker 0.0004

Son komanda yalnız nümunə tarifləridir; hesabınızın həqiqi tarifini yazın. API açarı lazım deyil. Əgər öz API açarlarınız varsa, read-only audit və tariflər:
    .venv/bin/python -m smartfive25.v26_observer --equity 100 --account-readonly

API açarlarını repoya yazmayın. V25 live service avtomatik yenilənmir.

## Qalan məhdudiyyətlər / release gate
- Tarixi 90/180/365 günlük backtest, out-of-sample və walk-forward yoxdur; gəlirlilik sübut edilməyib.
- Paper state yaddaşdadır, restart-da sıfırlanır; stream gap-də açıq virtual mövqelərin nəticəsi etibarsız sayılmalıdır. Funding, order-book spread/queue, real fill, liquidation fees və dinamik margin bracket modelləşdirilməyib.
- Binance private user-data stream, server-side canlı conditional entry, Mark Price qoruyucu stop, restart reconcile, portfolio/cross liquidation engine və real order routing hazır deyil. V25 live.py dəyişdirilməyib.
- Yeni risk modeli isolated collateral fərziyyəsinə əsaslanır; birjanın real margin parametrlərini əvəz etmir. Read-only audit real mövqelər üçün Binance-in liquidationPrice dəyərini göstərir.
- Real ticarətə keçməzdən əvvəl müstəqil test, canlı market feed yoxlaması, testnet, restart və qismən icra ssenariləri, daha sonra forward paper test tələb olunur.
- Heç bir gəlir və ya zərər həddi zəmanətli deyil.
