"""Candidate rating models suggested by the Gemini advisor (12/14), evaluated in build_ratings backtest."""
def whr_rolling(
    games,
    w2=14.0,
    prior=1.2,
    init_r=1500.0,
    color=True,
    step_days=7,
    iters_init=35,
    iters_inc=8,
    test_from=TEST_FROM,
):
    """Causal monthly-rolling WHR using exact O(T) tridiagonal Newton updates.

    Fits only games strictly before each test month, then predicts that month's
    games using each player's latest rating node and Laplace posterior variance
    plus Wiener process diffusion up to the game date.
    """
    ordered = sorted(games, key=lambda g: g[0])
    epoch = date.fromisoformat(WARMUP)
    day_of = lambda d: (date.fromisoformat(d) - epoch).days
    w2_nat = w2 / (SCALE ** 2)
    mu0 = (init_r - 1500.0) / SCALE
    init_var = 1.0 / max(1e-6, 0.5 * prior)  # curvature of prior at r = mu0
    cadv = COLOR_ADV if color else 0.0

    # Per-player time-node storage (append-only in chronological order)
    p_days = {}   # player -> [day_int, ...]
    p_r = {}      # player -> [natural_rating, ...]
    p_var = {}    # player -> latest node posterior variance
    p_games = {}  # player -> [[(opp, opp_node_idx, score, adv), ...], ...]

    def ensure_node(p, bucket_day):
        if p not in p_days:
            p_days[p] = [bucket_day]
            p_r[p] = [mu0]
            p_var[p] = init_var
            p_games[p] = [[]]
            return 0
        if p_days[p][-1] == bucket_day:
            return len(p_days[p]) - 1
        p_days[p].append(bucket_day)
        p_r[p].append(p_r[p][-1])
        p_games[p].append([])
        return len(p_days[p]) - 1

    def ingest(batch):
        for gm in batch:
            b, w = gm[1], gm[2]
            sb = 1.0 if gm[3] == "B" else 0.0
            bday = (day_of(gm[0]) // step_days) * step_days
            bi = ensure_node(b, bday)
            wi = ensure_node(w, bday)
            p_games[b][bi].append((w, wi, sb, +cadv))
            p_games[w][wi].append((b, bi, 1.0 - sb, -cadv))

    def newton_sweeps(n_iters):
        for _ in range(n_iters):
            for p, days in p_days.items():
                n = len(days)
                r = p_r[p]
                g = [0.0] * n
                diag = [1e-6] * n
                off = [0.0] * (n - 1)

                # Virtual-game prior anchored at mu0 on the player's first node
                x0 = max(-30.0, min(30.0, r[0] - mu0))
                p0 = 1.0 / (1.0 + math.exp(-x0))
                g[0] += prior * (1.0 - 2.0 * p0)
                diag[0] += 2.0 * prior * p0 * (1.0 - p0)

                # Game likelihood gradients & curvatures
                pg = p_games[p]
                for k in range(n):
                    rk = r[k]
                    gk = 0.0
                    dk = 0.0
                    for opp, oidx, s, adv in pg[k]:
                        diff = max(-30.0, min(30.0, rk - p_r[opp][oidx] + adv))
                        prob = 1.0 / (1.0 + math.exp(-diff))
                        gk += s - prob
                        dk += prob * (1.0 - prob)
                    g[k] += gk
                    diag[k] += dk

                # Wiener process transitions between consecutive active nodes
                for k in range(n - 1):
                    dt = max(1, days[k + 1] - days[k])
                    c = 1.0 / (w2_nat * dt)
                    dr = r[k + 1] - r[k]
                    g[k] += c * dr
                    g[k + 1] -= c * dr
                    diag[k] += c
                    diag[k + 1] += c
                    off[k] = -c

                # Thomas algorithm on SPD negative Hessian H * dx = g
                for k in range(1, n):
                    m = off[k - 1] / diag[k - 1]
                    diag[k] -= m * off[k - 1]
                    g[k] -= m * g[k - 1]

                # Exact Schur-complement posterior variance of the latest node
                p_var[p] = 1.0 / max(1e-6, diag[n - 1])

                dx = [0.0] * n
                dx[n - 1] = g[n - 1] / diag[n - 1]
                for k in range(n - 2, -1, -1):
                    dx[k] = (g[k] - off[k] * dx[k + 1]) / diag[k]
                for k in range(n):
                    r[k] += max(-1.5, min(1.5, dx[k]))

    # Group games by YYYY-MM
    by_month = defaultdict(list)
    for gm in ordered:
        by_month[gm[0][:7]].append(gm)
    months = sorted(by_month)
    test_ym = test_from[:7]

    # Warm-up fit on all strictly pre-test games
    pre_games = [gm for ym in months if ym < test_ym for gm in by_month[ym]]
    pre_in_test_ym = [gm for gm in by_month.get(test_ym, []) if gm[0] < test_from]
    ingest(pre_games + pre_in_test_ym)
    newton_sweeps(iters_init)

    # Monthly rolling predict -> ingest -> warm-start refit
    preds = []
    for ym in months:
        if ym < test_ym:
            continue
        mgames = [gm for gm in by_month[ym] if gm[0] >= test_from]
        if not mgames:
            continue
        for gm in mgames:
            d_int = day_of(gm[0])
            b, w = gm[1], gm[2]
            if b in p_r:
                rb = p_r[b][-1]
                vb = p_var[b] + w2_nat * max(0, d_int - p_days[b][-1])
            else:
                rb, vb = mu0, init_var
            if w in p_r:
                rw = p_r[w][-1]
                vw = p_var[w] + w2_nat * max(0, d_int - p_days[w][-1])
            else:
                rw, vw = mu0, init_var
            gphi = g_fn(math.sqrt(vb + vw))
            logit = max(-30.0, min(30.0, gphi * (rb - rw + cadv)))
            e = 1.0 / (1.0 + math.exp(-logit))
            preds.append((e, 1 if gm[3] == "B" else 0))

        ingest(mgames)
        newton_sweeps(iters_inc)

    rating = {
        p: (1500.0 + SCALE * p_r[p][-1], SCALE * math.sqrt(p_var[p]), (epoch + timedelta(days=p_days[p][-1])).isoformat())
        for p in p_r
    }
    return rating, preds


def glicko2_ct(
    games,
    tau=0.35,
    init_r=1300.0,
    init_rd=350.0,
    init_sig_week=0.06,
    min_rd=35.0,
    period="day",
    init_r_by_region=None,
    color=True,
    record=False,
    test_from=TEST_FROM,
):
    """Glicko-2 with exact elapsed-day inactivity growth, pre-prediction Step 6,
    configurable period ('day'|'week'|'month'), RD floor, and optional regional priors.
    """
    period_days = {"day": 1.0, "week": 7.0, "month": 30.4375}[period]
    # Scale per-period initial volatility to preserve annualized skill drift across periods
    init_sig = init_sig_week * math.sqrt(period_days / 7.0)
    min_phi = min_rd / SCALE
    max_phi = 350.0 / SCALE

    def pkey(d):
        if period == "day":
            return d
        if period == "week":
            return week_of(d)
        return d[:7] + "-01"

    ordered = sorted(games, key=lambda g: g[0])
    by_period = defaultdict(list)
    for gm in ordered:
        by_period[pkey(gm[0])].append(gm)
    periods = sorted(by_period)
    test_pk = pkey(test_from)
    cadv = COLOR_ADV if color else 0.0

    mu, phi, sig = {}, {}, {}
    last_day = {}
    preds = []
    history = defaultdict(list)
    ledger = defaultdict(list)

    def start_mu(p):
        r0 = init_r_by_region.get(region(p), init_r) if init_r_by_region else init_r
        return (r0 - 1500.0) / SCALE

    for pk in periods:
        pgames = by_period[pk]
        pk_date = date.fromisoformat(pk)
        touched = {p for gm in pgames for p in (gm[1], gm[2])}
        phi_pred = {}

        for p in touched:
            if p not in mu:
                mu[p] = start_mu(p)
                phi[p] = init_rd / SCALE
                sig[p] = init_sig
                last_day[p] = pk_date
                phi_pred[p] = phi[p]
            else:
                dt_periods = max(1.0, (pk_date - last_day[p]).days / period_days)
                inactive = max(0.0, dt_periods - 1.0)
                if inactive > 0.0:
                    phi[p] = min(max_phi, math.sqrt(phi[p] ** 2 + inactive * (sig[p] ** 2)))
                # Apply current-period Step 6 diffusion BEFORE making predictions
                phi_pred[p] = min(max_phi, math.sqrt(phi[p] ** 2 + sig[p] ** 2))

        if pk >= test_pk:
            for gm in pgames:
                if gm[0] < test_from:
                    continue
                b, w = gm[1], gm[2]
                gphi = g_fn(math.sqrt(phi_pred[b] ** 2 + phi_pred[w] ** 2))
                e = 1.0 / (1.0 + math.exp(-gphi * (mu[b] - mu[w] + cadv)))
                preds.append((e, 1 if gm[3] == "B" else 0))

        opp = defaultdict(list)
        max_date = {}
        for gm in pgames:
            b, w = gm[1], gm[2]
            gd = date.fromisoformat(gm[0])
            sb = 1.0 if gm[3] == "B" else 0.0
            opp[b].append((w, sb, +cadv, gm))
            opp[w].append((b, 1.0 - sb, -cadv, gm))
            if b not in max_date or gd > max_date[b]:
                max_date[b] = gd
            if w not in max_date or gd > max_date[w]:
                max_date[w] = gd

        new = {}
        for p, lst in opp.items():
            m0, f0, s0 = mu[p], phi[p], sig[p]
            v_inv, delta_sum, parts = 0.0, 0.0, []
            for o, s, adv, gm in lst:
                go = g_fn(phi[o])
                e = 1.0 / (1.0 + math.exp(-go * (m0 - mu[o] + adv)))
                v_inv += go * go * e * (1.0 - e)
                delta_sum += go * (s - e)
                # published pre-game probability: symmetric (both players' RD), same formula as the backtest
                gsym = g_fn(math.sqrt(phi_pred.get(p, f0) ** 2 + phi_pred.get(o, phi[o]) ** 2))
                e_pub = 1.0 / (1.0 + math.exp(-gsym * (m0 - mu[o] + adv)))
                parts.append((go * (s - e), e_pub, o, s, gm))
            v = 1.0 / max(1e-12, v_inv)
            delta = v * delta_sum

            a = math.log(s0 * s0)
            fx = lambda x: (
                (math.exp(x) * (delta ** 2 - f0 ** 2 - v - math.exp(x)))
                / (2.0 * (f0 ** 2 + v + math.exp(x)) ** 2)
                - (x - a) / (tau ** 2)
            )
            A = a
            if delta ** 2 > f0 ** 2 + v:
                B = math.log(delta ** 2 - f0 ** 2 - v)
            else:
                k = 1
                while fx(a - k * tau) < 0:
                    k += 1
                B = a - k * tau
            fA, fB = fx(A), fx(B)
            for _ in range(60):
                if abs(B - A) < 1e-6:
                    break
                C = A + (A - B) * fA / (fB - fA)
                fC = fx(C)
                if fC * fB <= 0:
                    A, fA = B, fB
                else:
                    fA /= 2.0
                B, fB = C, fC
            s1 = math.exp(A / 2.0)
            fstar = min(max_phi, math.sqrt(f0 ** 2 + s1 ** 2))
            f1 = max(min_phi, 1.0 / math.sqrt(1.0 / (fstar ** 2) + 1.0 / v))
            m1 = m0 + (f1 ** 2) * delta_sum
            new[p] = (m1, f1, s1)
            if record:
                for contrib, e, o, s, gm in parts:
                    ledger[p].append((gm[0], o, s, e, (f1 ** 2) * contrib * SCALE, gm[4], "B" if gm[1] == p else "W"))

        for p, (m1, f1, s1) in new.items():
            mu[p], phi[p], sig[p] = m1, f1, s1
            last_day[p] = max_date[p]
            if record:
                history[p].append((pk, 1500.0 + SCALE * m1, SCALE * f1))

    # current uncertainty: let RD grow for the days since each player's last game (display only)
    today = date.fromisoformat(TODAY) if "TODAY" in globals() else max(last_day.values())
    rating = {}
    for p in mu:
        idle = max(0.0, (today - last_day[p]).days / period_days)
        phi_now = min(max_phi, math.sqrt(phi[p] ** 2 + idle * sig[p] ** 2))
        rating[p] = (1500.0 + SCALE * mu[p], SCALE * phi_now, last_day[p].isoformat())
    return rating, preds, history, ledger


