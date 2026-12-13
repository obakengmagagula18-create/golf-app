from urllib.parse import quote, unquote
import json
from datetime import datetime, timedelta
from fastapi import FastAPI, Request, Form, HTTPException
from fastapi.responses import RedirectResponse
from fastapi.templating import Jinja2Templates
from database import (
    init_db,
    get_db_connection,
    delete_round,
    update_player_name,
    delete_player,
    get_course_for_date,
    update_round,
    delete_external_round
)
from handicap import (
    calculate_differential,
    calculate_hole_strokes,
    calculate_course_handicap,
    calculate_playing_handicap,
    calculate_handicap_index,
    get_lowest_differential_count
)

app = FastAPI(title="Brethren In Golf (BIG)")
templates = Jinja2Templates(directory="templates")


def get_current_user(request: Request) -> str | None:
    raw = request.cookies.get("big_user")
    return unquote(raw) if raw else None


@app.on_event("startup")
def startup_event():
    init_db()

def points_for_position(position: int | None, attended: bool = True) -> int:
    if not attended or position is None or position < 1:
        return 0
    table = {
        1: 40,
        2: 35,
        3: 32,
        4: 31,
        5: 30,
        6: 28,
        7: 27,
        8: 25,
        9: 24,
        10: 22,
    }
    return table.get(position, 20)

# --- LOGIN / LOGOUT ROUTES ---

@app.get("/login")
def login_page(request: Request):
    conn = get_db_connection()
    players = conn.execute("SELECT id, name FROM players ORDER BY name").fetchall()
    conn.close()
    return templates.TemplateResponse("login.html", {"request": request, "players": players})


@app.post("/login")
def login_submit(full_name: str = Form(...)):
    clean_name = full_name.strip()
    if not clean_name:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    existing = conn.execute(
        "SELECT id FROM players WHERE LOWER(name) = LOWER(?)", (clean_name,)
    ).fetchone()
    if not existing:
        conn.execute("INSERT INTO players (name) VALUES (?)", (clean_name,))
        conn.commit()
    conn.close()

    response = RedirectResponse(url="/", status_code=303)
    response.set_cookie(
        key="big_user",
        value=quote(clean_name),
        max_age=60 * 60 * 24 * 30,
        httponly=True,
        samesite="lax",
    )
    return response


@app.get("/logout")
def logout():
    response = RedirectResponse(url="/login", status_code=303)
    response.delete_cookie("big_user")
    return response


# --- DASHBOARD / LEADERBOARD ---

@app.get("/")
def dashboard(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    players = conn.execute("SELECT * FROM players ORDER BY name").fetchall()
    player_data = []

    for p in players:
        gp_rows = conn.execute(
            """
            SELECT game_date, finish_position, points_earned, attended
            FROM game_points
            WHERE player_id = ?
            ORDER BY game_date DESC
            """,
            (p["id"],),
        ).fetchall()

        total_points = sum(r["points_earned"] for r in gp_rows)
        games_attended = sum(1 for r in gp_rows if r["attended"] == 1)
        last_points = gp_rows[0]["points_earned"] if gp_rows else 0

        rounds = conn.execute(
            "SELECT score_differential FROM rounds WHERE player_id = ? ORDER BY date_played DESC, id DESC",
            (p["id"],),
        ).fetchall()
        diffs = [r["score_differential"] for r in rounds]
        h_index = calculate_handicap_index(diffs)

        player_data.append({
            "id": p["id"],
            "name": p["name"],
            "total_rounds": games_attended,
            "handicap_index": h_index if h_index is not None else "Unassigned",
            "h_index_sort": h_index if h_index is not None else 999.0,
            "points": total_points,
            "last_points": last_points,
            "trend": f"+{last_points}" if last_points > 0 else "— 0",
        })

    player_data.sort(key=lambda x: (-x["points"], -x["total_rounds"], x["h_index_sort"], x["name"]))

    total_games_played = conn.execute(
        "SELECT COUNT(DISTINCT game_date) AS cnt FROM game_points"
    ).fetchone()["cnt"]

    latest_game = conn.execute(
        """
        SELECT gp.game_date AS date_played, COALESCE(courses.course_name, 'Club Game') AS course_name
        FROM game_points gp
        LEFT JOIN tees ON gp.tee_id = tees.id
        LEFT JOIN courses ON tees.course_id = courses.id
        ORDER BY gp.game_date DESC
        LIMIT 1
        """
    ).fetchone()

# Fetch scheduled games from club_games for Upcoming Events
    raw_club_games = conn.execute(
        """
        SELECT id, title, game_date, tee_time, course_name, format_type
        FROM club_games
        ORDER BY game_date ASC, tee_time ASC
        LIMIT 3
        """
    ).fetchall()

    upcoming_events = []
    for g in raw_club_games:
        try:
            dt = datetime.strptime(g["game_date"], "%Y-%m-%d")
            month_str = dt.strftime("%b").upper()
            day_str = dt.strftime("%d")
            weekday_str = dt.strftime("%a")
        except ValueError:
            month_str = g["game_date"][:7]
            day_str = g["game_date"][8:10]
            weekday_str = "Game"

        upcoming_events.append({
            "id": g["id"],
            "month": month_str,
            "day": day_str,
            "title": g["title"],
            "meta": f"{weekday_str} • {g['tee_time']} | {g['course_name']}",
            "format_type": g["format_type"],
        })

    total_collected_purse = conn.execute(
        "SELECT COALESCE(SUM(amount_collected), 0) AS total FROM game_collections"
    ).fetchone()["total"]
    total_spent_purse = conn.execute(
        "SELECT COALESCE(SUM(amount), 0) AS total FROM club_expenses"
    ).fetchone()["total"]
    team_purse = total_collected_purse - total_spent_purse

    latest_collection = conn.execute(
        "SELECT game_date, amount_collected FROM game_collections ORDER BY game_date DESC, id DESC LIMIT 1"
    ).fetchone()
    last_game_purse = latest_collection["amount_collected"] if latest_collection else 0

    conn.close()

    return templates.TemplateResponse(
        "index.html",
        {
            "request": request,
            "players": player_data,
            "current_user": current_user,
            "total_games_played": total_games_played,
            "latest_game": latest_game,
            "team_purse": team_purse,
            "last_game_purse": last_game_purse,
            "upcoming_events": upcoming_events,
        },
    )


@app.post("/players/add")
def add_player(name: str = Form(...)):
    conn = get_db_connection()
    conn.execute("INSERT INTO players (name) VALUES (?)", (name.strip(),))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/", status_code=303)


@app.get("/courses")
def list_courses(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    courses = conn.execute("SELECT * FROM courses ORDER BY course_name").fetchall()
    course_list = []
    for c in courses:
        tees = conn.execute("SELECT * FROM tees WHERE course_id = ?", (c["id"],)).fetchall()
        course_list.append({"course": c, "tees": tees})
    conn.close()
    return templates.TemplateResponse(
        "courses.html",
        {"request": request, "courses": course_list, "current_user": current_user},
    )


@app.get("/courses/add")
def add_course_form(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)
    return templates.TemplateResponse(
        "add_course.html", {"request": request, "current_user": current_user}
    )


@app.post("/courses/add")
async def add_course_submit(request: Request):
    form_data = await request.form()
    course_name = form_data.get("course_name")
    location = form_data.get("location")
    tee_name = form_data.get("tee_name")
    course_rating = float(form_data.get("course_rating"))
    slope_rating = int(form_data.get("slope_rating"))
    par = int(form_data.get("par"))
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("INSERT INTO courses (course_name, location) VALUES (?, ?)", (course_name, location))
    course_id = cursor.lastrowid
    cursor.execute(
        "INSERT INTO tees (course_id, tee_name, course_rating, slope_rating, par) VALUES (?, ?, ?, ?, ?)",
        (course_id, tee_name, course_rating, slope_rating, par)
    )
    tee_id = cursor.lastrowid
    for i in range(1, 19):
        h_par = int(form_data.get(f"par_{i}", 4))
        h_si = int(form_data.get(f"si_{i}", i))
        cursor.execute(
            "INSERT INTO holes (tee_id, hole_number, par, stroke_index) VALUES (?, ?, ?, ?)",
            (tee_id, i, h_par, h_si)
        )
    conn.commit()
    conn.close()
    return RedirectResponse(url="/courses", status_code=303)


@app.get("/rounds/add")
def round_entry_form(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    players = conn.execute("SELECT * FROM players ORDER BY name").fetchall()
    tees = conn.execute("""
        SELECT tees.id, courses.course_name, tees.tee_name, tees.par, tees.slope_rating, tees.course_rating
        FROM tees JOIN courses ON tees.course_id = courses.id
        ORDER BY courses.course_name, tees.tee_name
    """).fetchall()
    conn.close()
    return templates.TemplateResponse(
        "round_entry.html",
        {"request": request, "players": players, "tees": tees, "current_user": current_user},
    )


@app.get("/tees/{tee_id}/holes")
def get_tee_holes(tee_id: int):
    conn = get_db_connection()
    holes = conn.execute("SELECT * FROM holes WHERE tee_id = ? ORDER BY hole_number", (tee_id,)).fetchall()
    conn.close()
    return [dict(h) for h in holes]


@app.post("/rounds/add")
async def round_entry_submit(request: Request):
    form_data = await request.form()
    entry_type = form_data.get("entry_type", "single")
    tee_id = int(form_data.get("tee_id"))
    date_played = form_data.get("date_played")
    conn = get_db_connection()
    cursor = conn.cursor()
    existing_tee_id = get_course_for_date(date_played)
    if existing_tee_id and existing_tee_id != tee_id:
        conn.close()
        raise HTTPException(
            status_code=400,
            detail="Conflict: A different course is already registered for this date. All players must play the same course on the same date."
        )

    tee = cursor.execute("SELECT * FROM tees WHERE id = ?", (tee_id,)).fetchone()
    if entry_type == "batch":
        player_ids = form_data.getlist("player_ids")
        for p_id_str in player_ids:
            p_id = int(p_id_str)
            gross_str = form_data.get(f"gross_{p_id}")
            if gross_str and gross_str.strip():
                gross_score = int(gross_str)
                adjusted_gross_score = gross_score
                score_diff = calculate_differential(tee["slope_rating"], tee["course_rating"], adjusted_gross_score)
                cursor.execute(
                    "INSERT INTO rounds (player_id, tee_id, date_played, gross_score, adjusted_gross_score, score_differential) VALUES (?, ?, ?, ?, ?, ?)",
                    (p_id, tee_id, date_played, gross_score, adjusted_gross_score, score_diff)
                )
        conn.commit()
        conn.close()
        return RedirectResponse(url="/", status_code=303)
    else:
        player_id = int(form_data.get("player_id"))
        entry_mode = form_data.get("entry_mode")
        if entry_mode == "gross":
            gross_score = int(form_data.get("gross_score"))
            adjusted_gross_score = gross_score
            score_diff = calculate_differential(tee["slope_rating"], tee["course_rating"], adjusted_gross_score)
            cursor.execute(
                "INSERT INTO rounds (player_id, tee_id, date_played, gross_score, adjusted_gross_score, score_differential) VALUES (?, ?, ?, ?, ?, ?)",
                (player_id, tee_id, date_played, gross_score, adjusted_gross_score, score_diff)
            )
        else:
            past_rounds = cursor.execute(
                "SELECT score_differential FROM rounds WHERE player_id = ? ORDER BY date_played DESC, id DESC",
                (player_id,)
            ).fetchall()
            diffs = [r["score_differential"] for r in past_rounds]
            h_index = calculate_handicap_index(diffs)
            ch = calculate_course_handicap(h_index, tee["slope_rating"], tee["course_rating"], tee["par"])
            holes = cursor.execute("SELECT * FROM holes WHERE tee_id = ? ORDER BY hole_number", (tee_id,)).fetchall()
            hole_map = {h["hole_number"]: h for h in holes}
            cursor.execute(
                "INSERT INTO rounds (player_id, tee_id, date_played, gross_score, adjusted_gross_score, score_differential) VALUES (?, ?, ?, 0, 0, 0)",
                (player_id, tee_id, date_played)
            )
            round_id = cursor.lastrowid
            total_gross = 0
            total_adjusted = 0
            for i in range(1, 19):
                strokes = int(form_data.get(f"hole_{i}", 4))
                total_gross += strokes
                h_info = hole_map.get(i)
                if h_info:
                    strokes_received = calculate_hole_strokes(ch, h_info["stroke_index"])
                    max_score = h_info["par"] + 2 + strokes_received
                    adj_strokes = min(strokes, max_score)
                else:
                    adj_strokes = strokes
                total_adjusted += adj_strokes
                cursor.execute(
                    "INSERT INTO hole_scores (round_id, hole_number, strokes, adjusted_strokes) VALUES (?, ?, ?, ?)",
                    (round_id, i, strokes, adj_strokes)
                )
            score_diff = calculate_differential(tee["slope_rating"], tee["course_rating"], total_adjusted)
            cursor.execute(
                "UPDATE rounds SET gross_score = ?, adjusted_gross_score = ?, score_differential = ? WHERE id = ?",
                (total_gross, total_adjusted, score_diff, round_id)
            )
        conn.commit()
        conn.close()
        return RedirectResponse(url=f"/players/{player_id}", status_code=303)


@app.post("/players/{player_id}/batch-rounds")
async def batch_add_player_rounds(player_id: int, request: Request):
    form_data = await request.form()
    game_keys = form_data.getlist("game_keys")
    conn = get_db_connection()
    cursor = conn.cursor()
    for key in game_keys:
        gross_str = form_data.get(f"score_{key}")
        if gross_str and gross_str.strip():
            date_played, tee_id_str = key.split("::")
            tee_id = int(tee_id_str)
            gross_score = int(gross_str)
            existing = cursor.execute(
                "SELECT id FROM rounds WHERE player_id = ? AND date_played = ?",
                (player_id, date_played)
            ).fetchone()
            if not existing:
                tee = cursor.execute("SELECT slope_rating, course_rating FROM tees WHERE id = ?", (tee_id,)).fetchone()
                score_diff = calculate_differential(tee["slope_rating"], tee["course_rating"], gross_score)
                cursor.execute(
                    "INSERT INTO rounds (player_id, tee_id, date_played, gross_score, adjusted_gross_score, score_differential) VALUES (?, ?, ?, ?, ?, ?)",
                    (player_id, tee_id, date_played, gross_score, gross_score, score_diff)
                )
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/players/{player_id}", status_code=303)


@app.get("/players/{player_id}")
def player_detail(request: Request, player_id: int):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    player = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")
    rounds = conn.execute("""
        SELECT rounds.*, courses.course_name, tees.tee_name
        FROM rounds
        JOIN tees ON rounds.tee_id = tees.id
        JOIN courses ON tees.course_id = courses.id
        WHERE rounds.player_id = ?
        ORDER BY rounds.date_played DESC, rounds.id DESC
    """, (player_id,)).fetchall()
    all_game_dates = conn.execute("""
        SELECT DISTINCT rounds.date_played, rounds.tee_id, courses.course_name, tees.tee_name
        FROM rounds
        JOIN tees ON rounds.tee_id = tees.id
        JOIN courses ON tees.course_id = courses.id
        ORDER BY rounds.date_played DESC
    """).fetchall()

    played_dates = {r["date_played"] for r in rounds}
    unplayed_games = [g for g in all_game_dates if g["date_played"] not in played_dates]

    diffs = [r["score_differential"] for r in rounds]
    h_index = calculate_handicap_index(diffs)
    lowest_count = get_lowest_differential_count(len(rounds))
    used_indices = set()
    if len(diffs) > 0:
        n = len(diffs)
        sample = diffs[:20] if n >= 20 else diffs[:n]
        sorted_sample = sorted(enumerate(sample), key=lambda x: x[1])
        lowest_items = sorted_sample[:lowest_count]
        used_indices = {item[0] for item in lowest_items}
    rounds_audit = []
    for idx, r in enumerate(rounds):
        rounds_audit.append({
            "round": r,
            "is_used": idx in used_indices and len(diffs) >= 5
        })
    conn.close()
    return templates.TemplateResponse("player_detail.html", {
        "request": request,
        "player": player,
        "rounds_audit": rounds_audit,
        "handicap_index": h_index if h_index is not None else "Unassigned",
        "total_rounds": len(rounds),
        "lowest_count": lowest_count,
        "unplayed_games": unplayed_games,
        "current_user": current_user,
    })

FORMAT_GUIDES = {
    "Individual Stableford": {
        "recommended_allowance": 95,
        "summary": "Points per hole based on Net score vs Par: Net Double Bogey or worse = 0 pts, Net Bogey = 1 pt, Net Par = 2 pts, Net Birdie = 3 pts, Net Eagle = 4 pts. Highest points wins.",
    },
    "Individual Medal (Stroke Play)": {
        "recommended_allowance": 95,
        "summary": "Every stroke counts. Total Gross strokes minus your Playing Handicap = Net Score. Lowest Net Score wins (Net Double Bogey max per hole applies for WHS).",
    },
    "Betterball Stableford (Pairs)": {
        "recommended_allowance": 85,
        "summary": "Players compete in pairs (Cart partners or Pair A vs Pair B). Both play their own ball; the higher Stableford points score on each hole counts for the pair.",
    },
    "Fourball Alliance (2 Scores to Count)": {
        "recommended_allowance": 85,
        "summary": "All 4 players in the group form one team. Each plays their own ball and the best 2 Stableford scores on each hole are added together.",
    },
}


def compute_tee_time(start_time_str: str, group_index: int, interval_mins: int) -> str:
    try:
        base_dt = datetime.strptime(start_time_str, "%H:%M")
        slot_dt = base_dt + timedelta(minutes=group_index * interval_mins)
        return slot_dt.strftime("%H:%M")
    except ValueError:
        return start_time_str


@app.get("/gameday")
def gameday(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    saved_plan = conn.execute("SELECT * FROM gameday_plans WHERE id = 1").fetchone()

    # Allow query overrides when user changes course/allowance via GET, otherwise load saved plan
    q_tee = request.query_params.get("tee_id")
    q_allowance = request.query_params.get("allowance")

    if q_tee and q_tee.isdigit():
        selected_tee_id = int(q_tee)
    elif saved_plan and saved_plan["tee_id"]:
        selected_tee_id = saved_plan["tee_id"]
    else:
        selected_tee_id = None

    if q_allowance and q_allowance.isdigit():
        allowance = int(q_allowance)
    elif saved_plan and saved_plan["allowance"] is not None:
        allowance = int(saved_plan["allowance"])
    else:
        allowance = 95

    game_date = (saved_plan["game_date"] if saved_plan and saved_plan["game_date"] else "")
    first_tee_time = (saved_plan["first_tee_time"] if saved_plan and saved_plan["first_tee_time"] else "07:30")
    tee_interval_mins = int(saved_plan["tee_interval_mins"]) if saved_plan and saved_plan["tee_interval_mins"] else 10
    game_format = (saved_plan["game_format"] if saved_plan and saved_plan["game_format"] else "Individual Stableford")
    scoring_notes = (saved_plan["scoring_notes"] if saved_plan and saved_plan["scoring_notes"] else FORMAT_GUIDES.get(game_format, {}).get("summary", ""))
    ntp_holes = (saved_plan["ntp_holes"] if saved_plan and saved_plan["ntp_holes"] else "All Par 3s (Holes 4, 8, 12, 16)")
    longest_drive_hole = (saved_plan["longest_drive_hole"] if saved_plan and saved_plan["longest_drive_hole"] else "Hole 18 (Par 5 — must finish on fairway)")
    side_contests = (saved_plan["side_contests"] if saved_plan and saved_plan["side_contests"] else "2-Club Pool & Birdie Pot | R50 Club Game Fee due before tee-off")
    club_announcements = (saved_plan["club_announcements"] if saved_plan and saved_plan["club_announcements"] else "Arrive 30 mins before tee time. Ready golf on all holes; pick up once out of Stableford points.")

    saved_roster = {}
    if saved_plan and saved_plan["roster_json"]:
        try:
            saved_roster = json.loads(saved_plan["roster_json"])
        except Exception:
            saved_roster = {}

    courses = conn.execute("""
        SELECT tees.id, courses.course_name, tees.tee_name, tees.slope_rating, tees.course_rating, tees.par
        FROM tees JOIN courses ON tees.course_id = courses.id
        ORDER BY courses.course_name, tees.tee_name
    """).fetchall()

    selected_tee = None
    if selected_tee_id:
        selected_tee = conn.execute(
            "SELECT tees.*, courses.course_name FROM tees JOIN courses ON tees.course_id = courses.id WHERE tees.id = ?",
            (selected_tee_id,),
        ).fetchone()

    # Load active members (or all players if status column isn't filtering)
    players = conn.execute("SELECT * FROM players ORDER BY name ASC").fetchall()
    player_rows = []

    for idx, p in enumerate(players):
        rounds = conn.execute(
            "SELECT score_differential FROM rounds WHERE player_id = ? ORDER BY date_played DESC, id DESC",
            (p["id"],),
        ).fetchall()
        diffs = [r["score_differential"] for r in rounds]
        h_index = calculate_handicap_index(diffs)

        if selected_tee and h_index is not None:
            ch = calculate_course_handicap(h_index, selected_tee["slope_rating"], selected_tee["course_rating"], selected_tee["par"])
            ph = calculate_playing_handicap(ch, allowance)
        else:
            ch = "N/A"
            ph = "N/A"

        p_key = str(p["id"])
        p_cfg = saved_roster.get(p_key, {})
        playing = p_cfg.get("playing", True)
        transport = p_cfg.get("transport", "Cart")  # "Cart" or "Walk"
        group_num = int(p_cfg.get("group", (idx // 4) + 1))

        player_rows.append({
            "id": p["id"],
            "name": p["name"],
            "handicap_index": h_index if h_index is not None else "Unassigned",
            "course_handicap": ch,
            "playing_handicap": ph,
            "playing": playing,
            "transport": transport,
            "group": group_num,
        })

    # Build grouped fourballs for the Player Communication Sheet
    groups_map = {}
    for pr in player_rows:
        if not pr["playing"]:
            continue
        g = pr["group"]
        groups_map.setdefault(g, []).append(pr)

    fourballs = []
    for g_idx, g_num in enumerate(sorted(groups_map.keys())):
        members_in_group = groups_map[g_num]
        # Sort cart riders first so cart partners appear side-by-side
        members_in_group.sort(key=lambda m: (0 if m["transport"] == "Cart" else 1, m["name"]))
        cart_riders = [m["name"] for m in members_in_group if m["transport"] == "Cart"]
        walkers = [m["name"] for m in members_in_group if m["transport"] != "Cart"]
        carts_needed = (len(cart_riders) + 1) // 2

        # Pair cart riders into Cart 1, Cart 2
        cart_pairs = []
        for i in range(0, len(cart_riders), 2):
            pair = cart_riders[i:i + 2]
            cart_pairs.append(" & ".join(pair))

        fourballs.append({
            "group_num": g_num,
            "tee_time": compute_tee_time(first_tee_time, g_idx, tee_interval_mins),
            "players": members_in_group,
            "carts_needed": carts_needed,
            "cart_pairs": cart_pairs,
            "walkers_count": len(walkers),
        })

    total_playing = sum(1 for pr in player_rows if pr["playing"])
    total_cart_riders = sum(1 for pr in player_rows if pr["playing"] and pr["transport"] == "Cart")
    total_walkers = total_playing - total_cart_riders
    total_carts_needed = sum(fb["carts_needed"] for fb in fourballs)

    upcoming_calendar = conn.execute(
        "SELECT id, title, game_date, tee_time, course_name, tee_id, format_type FROM club_games ORDER BY game_date ASC"
    ).fetchall()

    conn.close()

    return templates.TemplateResponse(
        "gameday.html",
        {
            "request": request,
            "current_user": current_user,
            "courses": courses,
            "selected_tee_id": selected_tee_id,
            "selected_tee": selected_tee,
            "allowance": allowance,
            "game_date": game_date,
            "first_tee_time": first_tee_time,
            "tee_interval_mins": tee_interval_mins,
            "game_format": game_format,
            "format_guides": FORMAT_GUIDES,
            "scoring_notes": scoring_notes,
            "ntp_holes": ntp_holes,
            "longest_drive_hole": longest_drive_hole,
            "side_contests": side_contests,
            "club_announcements": club_announcements,
            "player_rows": player_rows,
            "fourballs": fourballs,
            "total_playing": total_playing,
            "total_cart_riders": total_cart_riders,
            "total_walkers": total_walkers,
            "total_carts_needed": total_carts_needed,
            "upcoming_calendar": upcoming_calendar,
        },
    )


@app.post("/gameday/save")
async def save_gameday_plan(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    game_date = (form_data.get("game_date") or "").strip()
    first_tee_time = (form_data.get("first_tee_time") or "07:30").strip()
    interval_raw = (form_data.get("tee_interval_mins") or "10").strip()
    tee_interval_mins = int(interval_raw) if interval_raw.isdigit() else 10

    tee_id_raw = (form_data.get("tee_id") or "").strip()
    tee_id = int(tee_id_raw) if tee_id_raw.isdigit() else None

    allowance_raw = (form_data.get("allowance") or "95").strip()
    allowance = int(allowance_raw) if allowance_raw.isdigit() else 95

    game_format = (form_data.get("game_format") or "Individual Stableford").strip()
    scoring_notes = (form_data.get("scoring_notes") or "").strip()
    ntp_holes = (form_data.get("ntp_holes") or "").strip()
    longest_drive_hole = (form_data.get("longest_drive_hole") or "").strip()
    side_contests = (form_data.get("side_contests") or "").strip()
    club_announcements = (form_data.get("club_announcements") or "").strip()

    conn = get_db_connection()
    players = conn.execute("SELECT id FROM players").fetchall()
    roster = {}
    for p in players:
        pid = str(p["id"])
        playing = form_data.get(f"playing_{pid}") == "on"
        transport = form_data.get(f"transport_{pid}", "Cart")
        if transport not in {"Cart", "Walk"}:
            transport = "Cart"
        grp_raw = (form_data.get(f"group_{pid}") or "1").strip()
        grp = int(grp_raw) if grp_raw.isdigit() and int(grp_raw) > 0 else 1
        roster[pid] = {
            "playing": playing,
            "transport": transport,
            "group": grp,
        }

    conn.execute(
        """
        INSERT INTO gameday_plans (
            id, game_date, first_tee_time, tee_interval_mins, tee_id, allowance,
            game_format, scoring_notes, ntp_holes, longest_drive_hole, side_contests,
            club_announcements, roster_json, updated_at
        )
        VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
        ON CONFLICT(id) DO UPDATE SET
            game_date = excluded.game_date,
            first_tee_time = excluded.first_tee_time,
            tee_interval_mins = excluded.tee_interval_mins,
            tee_id = excluded.tee_id,
            allowance = excluded.allowance,
            game_format = excluded.game_format,
            scoring_notes = excluded.scoring_notes,
            ntp_holes = excluded.ntp_holes,
            longest_drive_hole = excluded.longest_drive_hole,
            side_contests = excluded.side_contests,
            club_announcements = excluded.club_announcements,
            roster_json = excluded.roster_json,
            updated_at = CURRENT_TIMESTAMP
        """,
        (
            game_date,
            first_tee_time,
            tee_interval_mins,
            tee_id,
            allowance,
            game_format,
            scoring_notes,
            ntp_holes,
            longest_drive_hole,
            side_contests,
            club_announcements,
            json.dumps(roster),
        ),
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url="/gameday", status_code=303)











@app.post("/round/delete/{round_id}")
def handle_delete_round(round_id: int):
    delete_round(round_id)
    return RedirectResponse(url="/", status_code=303)


@app.post("/player/edit/{player_id}")
def handle_edit_player(player_id: int, name: str = Form(...)):
    update_player_name(player_id, name)
    return RedirectResponse(url="/", status_code=303)


@app.post("/player/delete/{player_id}")
def handle_delete_player(player_id: int):
    delete_player(player_id)
    return RedirectResponse(url="/", status_code=303)


@app.get("/api/get-course-by-date")
def api_get_course_by_date(date_played: str):
    tee_id = get_course_for_date(date_played)
    return {"tee_id": tee_id}


@app.post("/round/edit/{round_id}")
async def handle_edit_round(round_id: int, request: Request):
    form_data = await request.form()
    gross = int(form_data.get("gross_score"))
    adj_gross = int(form_data.get("adjusted_gross_score"))
    conn = get_db_connection()
    row = conn.execute("""
        SELECT tees.slope_rating, tees.course_rating, rounds.player_id
        FROM rounds
        JOIN tees ON rounds.tee_id = tees.id
        WHERE rounds.id = ?
    """, (round_id,)).fetchone()
    if row:
        diff = calculate_differential(row["slope_rating"], row["course_rating"], adj_gross)
        update_round(round_id, gross, adj_gross, diff)
        player_id = row["player_id"]
    else:
        player_id = ""
    conn.close()
    return RedirectResponse(url=f"/players/{player_id}", status_code=303)


# --- AUDITOR ROUTES ---

@app.get("/audit")
def audit_dashboard(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    players = conn.execute("SELECT * FROM players ORDER BY name").fetchall()
    conn.close()
    return templates.TemplateResponse(
        "audit_select.html",
        {"request": request, "players": players, "current_user": current_user},
    )


@app.get("/audit/{player_id}")
def audit_player(request: Request, player_id: int):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    player = conn.execute("SELECT * FROM players WHERE id = ?", (player_id,)).fetchone()
    if not player:
        raise HTTPException(status_code=404, detail="Player not found")

    local_rounds = conn.execute("""
        SELECT date_played, score_differential, gross_score
        FROM rounds WHERE player_id = ?
        ORDER BY date_played DESC
    """, (player_id,)).fetchall()

    ext_rounds = conn.execute("""
        SELECT id, date_played, course_name, gross_score, course_rating, slope_rating, score_differential
        FROM external_rounds WHERE player_id = ?
        ORDER BY date_played DESC
    """, (player_id,)).fetchall()

    local_diffs = [r["score_differential"] for r in local_rounds]
    official_hi = calculate_handicap_index(local_diffs)

    hna_handicap = player["hna_handicap"]

    if hna_handicap is not None:
        reimagined_hi = hna_handicap
        variance_pct = 0.0
        if hna_handicap > 0 and official_hi is not None:
            variance_pct = ((official_hi - hna_handicap) / hna_handicap) * 100
        ext_count_display = "Official HNA"
    else:
        ext_diffs = [r["score_differential"] for r in ext_rounds]
        avg_local_diff = sum(local_diffs) / len(local_diffs) if local_diffs else 0.0
        avg_ext_diff = sum(ext_diffs) / len(ext_diffs) if ext_diffs else 0.0
        variance_pct = 0.0
        if avg_ext_diff > 0:
            variance_pct = ((avg_local_diff - avg_ext_diff) / avg_ext_diff) * 100

        combined_records = []
        for r in local_rounds:
            combined_records.append({"date": r["date_played"], "diff": r["score_differential"], "type": "Local"})
        for r in ext_rounds:
            combined_records.append({"date": r["date_played"], "diff": r["score_differential"], "type": "External"})

        combined_records.sort(key=lambda x: x["date"], reverse=True)
        recent_20 = [r["diff"] for r in combined_records[:20]]
        reimagined_hi = calculate_handicap_index(recent_20)
        ext_count_display = len(ext_rounds)

    selected_tee_id = request.query_params.get("tee_id")
    playing_handicap = None
    selected_tee = None
    courses = conn.execute("""
        SELECT tees.id, courses.course_name, tees.tee_name, tees.slope_rating, tees.course_rating, tees.par
        FROM tees JOIN courses ON tees.course_id = courses.id
        ORDER BY courses.course_name, tees.tee_name
    """).fetchall()

    if selected_tee_id and reimagined_hi is not None:
        selected_tee = conn.execute("""
            SELECT tees.*, courses.course_name
            FROM tees JOIN courses ON tees.course_id = courses.id
            WHERE tees.id = ?
        """, (selected_tee_id,)).fetchone()
        if selected_tee:
            ch = calculate_course_handicap(reimagined_hi, selected_tee["slope_rating"], selected_tee["course_rating"], selected_tee["par"])
            playing_handicap = calculate_playing_handicap(ch, 100)

    conn.close()
    return templates.TemplateResponse("audit.html", {
        "request": request,
        "player": player,
        "local_count": len(local_rounds),
        "ext_count": ext_count_display,
        "hna_handicap": hna_handicap,
        "variance_pct": round(variance_pct, 1),
        "official_hi": official_hi if official_hi is not None else "N/A",
        "reimagined_hi": reimagined_hi if reimagined_hi is not None else "N/A",
        "ext_rounds": ext_rounds,
        "courses": courses,
        "selected_tee_id": selected_tee_id,
        "playing_handicap": playing_handicap,
        "selected_tee": selected_tee,
        "current_user": current_user,
    })


@app.post("/audit/{player_id}/hna")
async def update_hna_handicap(player_id: int, request: Request):
    form_data = await request.form()
    hna_str = form_data.get("hna_handicap")
    hna_val = float(hna_str) if hna_str and hna_str.strip() else None
    conn = get_db_connection()
    conn.execute("UPDATE players SET hna_handicap = ? WHERE id = ?", (hna_val, player_id))
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/audit/{player_id}", status_code=303)


@app.post("/audit/{player_id}/add")
async def add_audit_score(player_id: int, request: Request):
    form_data = await request.form()
    date_played = form_data.get("date_played")
    course_name = form_data.get("course_name")
    gross_score = int(form_data.get("gross_score"))
    course_rating = float(form_data.get("course_rating"))
    slope_rating = int(form_data.get("slope_rating"))
    score_diff = calculate_differential(slope_rating, course_rating, gross_score)
    conn = get_db_connection()
    conn.execute(
        "INSERT INTO external_rounds (player_id, date_played, course_name, gross_score, course_rating, slope_rating, score_differential) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (player_id, date_played, course_name, gross_score, course_rating, slope_rating, score_diff)
    )
    conn.commit()
    conn.close()
    return RedirectResponse(url=f"/audit/{player_id}", status_code=303)


@app.post("/audit/delete/{ext_round_id}")
def handle_delete_ext_round(ext_round_id: int, request: Request):
    player_id = request.query_params.get("player_id")
    delete_external_round(ext_round_id)
    return RedirectResponse(url=f"/audit/{player_id}", status_code=303)

@app.get("/leaderboard")
def leaderboard_page(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    players = conn.execute("SELECT * FROM players ORDER BY name").fetchall()
    tees = conn.execute("""
        SELECT tees.id, courses.course_name, tees.tee_name
        FROM tees JOIN courses ON tees.course_id = courses.id
        ORDER BY courses.course_name, tees.tee_name
    """).fetchall()

    # All recorded game dates in game_points, plus any round dates not yet recorded
    recorded_games = conn.execute("""
        SELECT
            gp.game_date,
            gp.tee_id,
            COALESCE(courses.course_name, 'Club Game') AS course_name,
            COUNT(CASE WHEN gp.attended = 1 THEN 1 END) AS attendees,
            MAX(gp.points_earned) AS top_points
        FROM game_points gp
        LEFT JOIN tees ON gp.tee_id = tees.id
        LEFT JOIN courses ON tees.course_id = courses.id
        GROUP BY gp.game_date, gp.tee_id
        ORDER BY gp.game_date DESC
    """).fetchall()

    # Build season totals per player from game_points
    season_rows = []
    total_games_count = len(recorded_games)

    for p in players:
        gp_rows = conn.execute("""
            SELECT game_date, finish_position, points_earned, attended
            FROM game_points
            WHERE player_id = ?
            ORDER BY game_date DESC
        """, (p["id"],)).fetchall()

        total_points = sum(r["points_earned"] for r in gp_rows)
        games_attended = sum(1 for r in gp_rows if r["attended"] == 1)
        last_points = gp_rows[0]["points_earned"] if gp_rows else 0

        rounds = conn.execute(
            "SELECT score_differential FROM rounds WHERE player_id = ? ORDER BY date_played DESC, id DESC",
            (p["id"],),
        ).fetchall()
        diffs = [r["score_differential"] for r in rounds]
        h_index = calculate_handicap_index(diffs)

        season_rows.append({
            "id": p["id"],
            "name": p["name"],
            "total_points": total_points,
            "games_attended": games_attended,
            "last_points": last_points,
            "handicap_index": h_index if h_index is not None else "Unassigned",
            "h_index_sort": h_index if h_index is not None else 999.0,
        })

    season_rows.sort(key=lambda x: (-x["total_points"], -x["games_attended"], x["h_index_sort"], x["name"]))
    conn.close()

    return templates.TemplateResponse(
        "leaderboard.html",
        {
            "request": request,
            "current_user": current_user,
            "standings": season_rows,
            "champion": season_rows[0] if season_rows else None,
            "players": players,
            "tees": tees,
            "recorded_games": recorded_games,
            "total_games_count": total_games_count,
        },
    )

@app.post("/leaderboard/record")
async def record_game_leaderboard(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    game_date = (form_data.get("game_date") or "").strip()
    tee_id_raw = form_data.get("tee_id")
    tee_id = int(tee_id_raw) if tee_id_raw and tee_id_raw.strip() else None

    if not game_date:
        return RedirectResponse(url="/leaderboard", status_code=303)

    conn = get_db_connection()
    players = conn.execute("SELECT id FROM players").fetchall()

    for p in players:
        pid = p["id"]
        attended = form_data.get(f"attended_{pid}") == "on"
        pos_raw = (form_data.get(f"pos_{pid}") or "").strip()
        position = int(pos_raw) if (attended and pos_raw.isdigit() and int(pos_raw) > 0) else None
        pts = points_for_position(position, attended=attended)

        conn.execute("""
            INSERT INTO game_points (game_date, tee_id, player_id, finish_position, points_earned, attended)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(game_date, player_id) DO UPDATE SET
                tee_id = excluded.tee_id,
                finish_position = excluded.finish_position,
                points_earned = excluded.points_earned,
                attended = excluded.attended
        """, (game_date, tee_id, pid, position, pts, 1 if attended else 0))

    conn.commit()
    conn.close()
    return RedirectResponse(url="/leaderboard", status_code=303)
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    edit_date = (request.query_params.get("edit_date") or "").strip()
    edit_tee_raw = (request.query_params.get("tee_id") or "").strip()
    edit_tee_id = int(edit_tee_raw) if edit_tee_raw.isdigit() else None

    conn = get_db_connection()
    players = conn.execute("SELECT * FROM players ORDER BY name").fetchall()
    tees = conn.execute("""
        SELECT tees.id, courses.course_name, tees.tee_name
        FROM tees JOIN courses ON tees.course_id = courses.id
        ORDER BY courses.course_name, tees.tee_name
    """).fetchall()

    recorded_games = conn.execute("""
        SELECT
            gp.game_date,
            gp.tee_id,
            COALESCE(courses.course_name, 'Club Game') AS course_name,
            COUNT(CASE WHEN gp.attended = 1 THEN 1 END) AS attendees,
            MAX(gp.points_earned) AS top_points
        FROM game_points gp
        LEFT JOIN tees ON gp.tee_id = tees.id
        LEFT JOIN courses ON tees.course_id = courses.id
        GROUP BY gp.game_date, gp.tee_id
        ORDER BY gp.game_date DESC
    """).fetchall()

    season_rows = []
    total_games_count = len(recorded_games)

    for p in players:
        gp_rows = conn.execute("""
            SELECT game_date, finish_position, points_earned, attended
            FROM game_points
            WHERE player_id = ?
            ORDER BY game_date DESC
        """, (p["id"],)).fetchall()

        total_points = sum(r["points_earned"] for r in gp_rows)
        games_attended = sum(1 for r in gp_rows if r["attended"] == 1)
        last_points = gp_rows[0]["points_earned"] if gp_rows else 0

        rounds = conn.execute(
            "SELECT score_differential FROM rounds WHERE player_id = ? ORDER BY date_played DESC, id DESC",
            (p["id"],),
        ).fetchall()
        diffs = [r["score_differential"] for r in rounds]
        h_index = calculate_handicap_index(diffs)

        season_rows.append({
            "id": p["id"],
            "name": p["name"],
            "total_points": total_points,
            "games_attended": games_attended,
            "last_points": last_points,
            "handicap_index": h_index if h_index is not None else "Unassigned",
            "h_index_sort": h_index if h_index is not None else 999.0,
        })

    season_rows.sort(key=lambda x: (-x["total_points"], -x["games_attended"], x["h_index_sort"], x["name"]))

    edit_entries = {}
    detected_tee_id = edit_tee_id
    if edit_date:
        if detected_tee_id is not None:
            existing_rows = conn.execute("""
                SELECT player_id, finish_position, points_earned, attended, tee_id
                FROM game_points
                WHERE game_date = ? AND (tee_id = ? OR tee_id IS NULL)
            """, (edit_date, detected_tee_id)).fetchall()
        else:
            existing_rows = conn.execute("""
                SELECT player_id, finish_position, points_earned, attended, tee_id
                FROM game_points
                WHERE game_date = ?
            """, (edit_date,)).fetchall()

        for r in existing_rows:
            edit_entries[r["player_id"]] = {
                "attended": bool(r["attended"]),
                "finish_position": r["finish_position"],
                "points_earned": r["points_earned"],
            }
            if detected_tee_id is None and r["tee_id"] is not None:
                detected_tee_id = r["tee_id"]

    conn.close()

    return templates.TemplateResponse(
        "leaderboard.html",
        {
            "request": request,
            "current_user": current_user,
            "standings": season_rows,
            "champion": season_rows[0] if season_rows else None,
            "players": players,
            "tees": tees,
            "recorded_games": recorded_games,
            "total_games_count": total_games_count,
            "edit_date": edit_date,
            "edit_tee_id": detected_tee_id,
            "edit_entries": edit_entries,
        },
    )

# --- CLUB CALENDAR ROUTES ---

@app.get("/calendar")
def calendar_page(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    edit_id_raw = (request.query_params.get("edit_id") or "").strip()
    edit_id = int(edit_id_raw) if edit_id_raw.isdigit() else None

    conn = get_db_connection()
    games = conn.execute(
        """
        SELECT cg.*, tees.tee_name
        FROM club_games cg
        LEFT JOIN tees ON cg.tee_id = tees.id
        ORDER BY cg.game_date ASC, cg.tee_time ASC
        """
    ).fetchall()

    tees = conn.execute(
        """
        SELECT tees.id, courses.course_name, tees.tee_name
        FROM tees JOIN courses ON tees.course_id = courses.id
        ORDER BY courses.course_name, tees.tee_name
        """
    ).fetchall()

    game_to_edit = None
    if edit_id is not None:
        game_to_edit = conn.execute(
            "SELECT * FROM club_games WHERE id = ?", (edit_id,)
        ).fetchone()

    conn.close()

    return templates.TemplateResponse(
        "calendar.html",
        {
            "request": request,
            "current_user": current_user,
            "games": games,
            "tees": tees,
            "game_to_edit": game_to_edit,
        },
    )


@app.post("/calendar/add")
async def add_club_game(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    title = (form_data.get("title") or "").strip()
    game_date = (form_data.get("game_date") or "").strip()
    tee_time = (form_data.get("tee_time") or "07:30").strip()
    tee_id_raw = (form_data.get("tee_id") or "").strip()
    tee_id = int(tee_id_raw) if tee_id_raw.isdigit() else None
    course_name = (form_data.get("course_name") or "").strip()
    format_type = (form_data.get("format_type") or "Medal / Stableford").strip()
    notes = (form_data.get("notes") or "").strip()

    conn = get_db_connection()
    if tee_id is not None and not course_name:
        tee_row = conn.execute(
            """
            SELECT courses.course_name
            FROM tees JOIN courses ON tees.course_id = courses.id
            WHERE tees.id = ?
            """,
            (tee_id,),
        ).fetchone()
        if tee_row:
            course_name = tee_row["course_name"]

    if not course_name:
        course_name = "Club Course"
    if not title:
        title = f"{course_name} Club Game"

    if title and game_date:
        conn.execute(
            """
            INSERT INTO club_games (title, game_date, tee_time, course_name, tee_id, format_type, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (title, game_date, tee_time, course_name, tee_id, format_type, notes),
        )
        conn.commit()
    conn.close()
    return RedirectResponse(url="/calendar", status_code=303)


@app.post("/calendar/edit/{game_id}")
async def edit_club_game(game_id: int, request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    title = (form_data.get("title") or "").strip()
    game_date = (form_data.get("game_date") or "").strip()
    tee_time = (form_data.get("tee_time") or "07:30").strip()
    tee_id_raw = (form_data.get("tee_id") or "").strip()
    tee_id = int(tee_id_raw) if tee_id_raw.isdigit() else None
    course_name = (form_data.get("course_name") or "").strip()
    format_type = (form_data.get("format_type") or "Medal / Stableford").strip()
    notes = (form_data.get("notes") or "").strip()

    conn = get_db_connection()
    if tee_id is not None and not course_name:
        tee_row = conn.execute(
            """
            SELECT courses.course_name
            FROM tees JOIN courses ON tees.course_id = courses.id
            WHERE tees.id = ?
            """,
            (tee_id,),
        ).fetchone()
        if tee_row:
            course_name = tee_row["course_name"]

    if not course_name:
        course_name = "Club Course"
    if not title:
        title = f"{course_name} Club Game"

    if title and game_date:
        conn.execute(
            """
            UPDATE club_games
            SET title = ?, game_date = ?, tee_time = ?, course_name = ?, tee_id = ?, format_type = ?, notes = ?
            WHERE id = ?
            """,
            (title, game_date, tee_time, course_name, tee_id, format_type, notes, game_id),
        )
        conn.commit()
    conn.close()
    return RedirectResponse(url="/calendar", status_code=303)


@app.post("/calendar/delete/{game_id}")
def delete_club_game(game_id: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM club_games WHERE id = ?", (game_id,))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/calendar", status_code=303)

# --- MEMBERSHIP ADMINISTRATION ROUTES ---

@app.get("/membership")
def membership_page(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    status_filter = (request.query_params.get("status") or "All").strip()
    search_query = (request.query_params.get("q") or "").strip().lower()
    edit_id_raw = (request.query_params.get("edit_id") or "").strip()
    edit_id = int(edit_id_raw) if edit_id_raw.isdigit() else None

    conn = get_db_connection()
    raw_players = conn.execute("SELECT * FROM players ORDER BY name ASC").fetchall()

    members = []
    active_count = 0
    inactive_count = 0
    suspended_count = 0

    for p in raw_players:
        p_status = p["status"] if "status" in p.keys() and p["status"] else "Active"
        if p_status == "Active":
            active_count += 1
        elif p_status == "Inactive":
            inactive_count += 1
        elif p_status == "Suspended":
            suspended_count += 1

        rounds = conn.execute(
            "SELECT score_differential FROM rounds WHERE player_id = ? ORDER BY date_played DESC, id DESC",
            (p["id"],),
        ).fetchall()
        diffs = [r["score_differential"] for r in rounds]
        h_index = calculate_handicap_index(diffs)

        pts_row = conn.execute(
            """
            SELECT
                COALESCE(SUM(points_earned), 0) AS total_points,
                COALESCE(SUM(CASE WHEN attended = 1 THEN 1 ELSE 0 END), 0) AS games_attended
            FROM game_points
            WHERE player_id = ?
            """,
            (p["id"],),
        ).fetchone()

        member_obj = {
            "id": p["id"],
            "name": p["name"],
            "email": p["email"] if "email" in p.keys() and p["email"] else "",
            "phone": p["phone"] if "phone" in p.keys() and p["phone"] else "",
            "home_club": p["home_club"] if "home_club" in p.keys() and p["home_club"] else "",
            "member_role": p["member_role"] if "member_role" in p.keys() and p["member_role"] else "Member",
            "status": p_status,
            "joined_date": p["joined_date"] if "joined_date" in p.keys() and p["joined_date"] else "",
            "notes": p["notes"] if "notes" in p.keys() and p["notes"] else "",
            "hna_handicap": p["hna_handicap"],
            "handicap_index": h_index if h_index is not None else "Unassigned",
            "total_points": pts_row["total_points"],
            "games_attended": pts_row["games_attended"],
            "rounds_logged": len(rounds),
        }

        matches_status = (status_filter == "All") or (member_obj["status"].lower() == status_filter.lower())
        matches_search = (
            not search_query
            or search_query in member_obj["name"].lower()
            or search_query in member_obj["email"].lower()
            or search_query in member_obj["home_club"].lower()
            or search_query in member_obj["member_role"].lower()
        )
        if matches_status and matches_search:
            members.append(member_obj)

    member_to_edit = None
    if edit_id is not None:
        row = conn.execute("SELECT * FROM players WHERE id = ?", (edit_id,)).fetchone()
        if row:
            member_to_edit = {
                "id": row["id"],
                "name": row["name"],
                "email": row["email"] if "email" in row.keys() and row["email"] else "",
                "phone": row["phone"] if "phone" in row.keys() and row["phone"] else "",
                "home_club": row["home_club"] if "home_club" in row.keys() and row["home_club"] else "",
                "member_role": row["member_role"] if "member_role" in row.keys() and row["member_role"] else "Member",
                "status": row["status"] if "status" in row.keys() and row["status"] else "Active",
                "joined_date": row["joined_date"] if "joined_date" in row.keys() and row["joined_date"] else "",
                "notes": row["notes"] if "notes" in row.keys() and row["notes"] else "",
                "hna_handicap": row["hna_handicap"],
            }

    conn.close()

    return templates.TemplateResponse(
        "membership.html",
        {
            "request": request,
            "current_user": current_user,
            "members": members,
            "total_members": len(raw_players),
            "active_count": active_count,
            "inactive_count": inactive_count,
            "suspended_count": suspended_count,
            "status_filter": status_filter,
            "search_query": request.query_params.get("q") or "",
            "member_to_edit": member_to_edit,
        },
    )


@app.post("/membership/add")
async def add_member(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    name = (form_data.get("name") or "").strip()
    email = (form_data.get("email") or "").strip() or None
    phone = (form_data.get("phone") or "").strip() or None
    home_club = (form_data.get("home_club") or "").strip() or None
    member_role = (form_data.get("member_role") or "Member").strip()
    status = (form_data.get("status") or "Active").strip()
    joined_date = (form_data.get("joined_date") or "").strip() or None
    notes = (form_data.get("notes") or "").strip() or None
    hna_raw = (form_data.get("hna_handicap") or "").strip()
    hna_val = float(hna_raw) if hna_raw else None

    if name:
        conn = get_db_connection()
        conn.execute(
            """
            INSERT INTO players (name, hna_handicap, email, phone, home_club, member_role, status, joined_date, notes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (name, hna_val, email, phone, home_club, member_role, status, joined_date, notes),
        )
        conn.commit()
        conn.close()

    return RedirectResponse(url="/membership", status_code=303)


@app.post("/membership/edit/{player_id}")
async def edit_member(player_id: int, request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    name = (form_data.get("name") or "").strip()
    email = (form_data.get("email") or "").strip() or None
    phone = (form_data.get("phone") or "").strip() or None
    home_club = (form_data.get("home_club") or "").strip() or None
    member_role = (form_data.get("member_role") or "Member").strip()
    status = (form_data.get("status") or "Active").strip()
    joined_date = (form_data.get("joined_date") or "").strip() or None
    notes = (form_data.get("notes") or "").strip() or None
    hna_raw = (form_data.get("hna_handicap") or "").strip()
    hna_val = float(hna_raw) if hna_raw else None

    if name:
        conn = get_db_connection()
        conn.execute(
            """
            UPDATE players
            SET name = ?, hna_handicap = ?, email = ?, phone = ?, home_club = ?, member_role = ?, status = ?, joined_date = ?, notes = ?
            WHERE id = ?
            """,
            (name, hna_val, email, phone, home_club, member_role, status, joined_date, notes, player_id),
        )
        conn.commit()
        conn.close()

    return RedirectResponse(url="/membership", status_code=303)


@app.post("/membership/status/{player_id}")
async def toggle_member_status(player_id: int, request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    new_status = (form_data.get("status") or "Active").strip()
    if new_status in {"Active", "Inactive", "Suspended"}:
        conn = get_db_connection()
        conn.execute("UPDATE players SET status = ? WHERE id = ?", (new_status, player_id))
        conn.commit()
        conn.close()

    return RedirectResponse(url="/membership", status_code=303)


@app.post("/membership/delete/{player_id}")
def remove_member(player_id: int):
    delete_player(player_id)
    return RedirectResponse(url="/membership", status_code=303)

@app.get("/handicap")
def handicap_overview(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()
    players = conn.execute("SELECT * FROM players ORDER BY name ASC").fetchall()
    rows = []

    for p in players:
        rounds = conn.execute(
            "SELECT score_differential, date_played FROM rounds WHERE player_id = ? ORDER BY date_played DESC, id DESC",
            (p["id"],),
        ).fetchall()
        diffs = [r["score_differential"] for r in rounds]
        h_index = calculate_handicap_index(diffs)
        lowest_count = get_lowest_differential_count(len(rounds))
        latest_date = rounds[0]["date_played"] if rounds else "No rounds"

        rows.append({
            "id": p["id"],
            "name": p["name"],
            "handicap_index": h_index if h_index is not None else "Unassigned",
            "h_sort": h_index if h_index is not None else 999.0,
            "total_rounds": len(rounds),
            "lowest_count": lowest_count,
            "latest_date": latest_date,
            "hna_handicap": p["hna_handicap"] if "hna_handicap" in p.keys() else None,
        })

    conn.close()
    assigned_count = sum(1 for r in rows if r["handicap_index"] != "Unassigned")

    return templates.TemplateResponse(
        "handicap.html",
        {
            "request": request,
            "current_user": current_user,
            "members": rows,
            "assigned_count": assigned_count,
        },
    )


# --- CLUB FINANCE ROUTES ---

@app.get("/finance")
def finance_page(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    conn = get_db_connection()

    # Auto-sync any game_points dates that don't yet have a game_collections entry (R50 per attended player)
    unrecorded_dates = conn.execute(
        """
        SELECT
            gp.game_date,
            COUNT(CASE WHEN gp.attended = 1 THEN 1 END) AS attendees
        FROM game_points gp
        WHERE gp.game_date NOT IN (SELECT game_date FROM game_collections)
        GROUP BY gp.game_date
        ORDER BY gp.game_date ASC
        """
    ).fetchall()

    for row in unrecorded_dates:
        attendees = row["attendees"] or 0
        collected = attendees * 50
        conn.execute(
            """
            INSERT OR IGNORE INTO game_collections (game_date, fee_per_player, players_paid, amount_collected, notes, recorded_by)
            VALUES (?, 50, ?, ?, 'Auto-calculated from game attendance (R50/player)', 'System')
            """,
            (row["game_date"], attendees, collected),
        )
    if unrecorded_dates:
        conn.commit()

    collections = conn.execute(
        "SELECT * FROM game_collections ORDER BY game_date DESC, id DESC"
    ).fetchall()

    expenses = conn.execute(
        "SELECT * FROM club_expenses ORDER BY expense_date DESC, id DESC"
    ).fetchall()

    total_collected = sum(c["amount_collected"] for c in collections)
    total_spent = sum(e["amount"] for e in expenses)
    current_balance = total_collected - total_spent
    last_game_collected = collections[0]["amount_collected"] if collections else 0

    players = conn.execute("SELECT id, name FROM players ORDER BY name ASC").fetchall()

    # Build chronological ledger entries with running balance
    ledger_events = []
    for c in collections:
        ledger_events.append({
            "sort_key": (c["game_date"], f"1-{c['id']:06d}"),
            "date": c["game_date"],
            "entry_type": "Collection",
            "title": f"Game Day Collection ({c['players_paid']} paid @ R{c['fee_per_player']})",
            "notes": c["notes"] or "",
            "recorded_by": c["recorded_by"] or "Admin",
            "credit": c["amount_collected"],
            "debit": 0,
            "ref_id": c["id"],
            "players_paid": c["players_paid"],
            "fee_per_player": c["fee_per_player"],
        })

    for e in expenses:
        ledger_events.append({
            "sort_key": (e["expense_date"], f"2-{e['id']:06d}"),
            "date": e["expense_date"],
            "entry_type": "Expense",
            "title": f"{e['title']} [{e['category']}]",
            "notes": e["notes"] or "",
            "recorded_by": e["recorded_by"] or "Admin",
            "credit": 0,
            "debit": e["amount"],
            "ref_id": e["id"],
        })

    ledger_events.sort(key=lambda x: x["sort_key"])
    running = 0
    for item in ledger_events:
        running += item["credit"] - item["debit"]
        item["running_balance"] = running

    # Show most recent first for transparency
    ledger_events.reverse()

    conn.close()

    return templates.TemplateResponse(
        "finance.html",
        {
            "request": request,
            "current_user": current_user,
            "collections": collections,
            "expenses": expenses,
            "ledger_events": ledger_events,
            "total_collected": total_collected,
            "total_spent": total_spent,
            "current_balance": current_balance,
            "last_game_collected": last_game_collected,
            "players": players,
        },
    )


@app.post("/finance/collection/save")
async def save_game_collection(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    game_date = (form_data.get("game_date") or "").strip()
    fee_raw = (form_data.get("fee_per_player") or "50").strip()
    players_paid_raw = (form_data.get("players_paid") or "0").strip()
    notes = (form_data.get("notes") or "").strip() or None

    fee_per_player = int(fee_raw) if fee_raw.isdigit() else 50
    players_paid = int(players_paid_raw) if players_paid_raw.isdigit() else 0
    amount_collected = fee_per_player * players_paid

    if game_date:
        conn = get_db_connection()
        conn.execute(
            """
            INSERT INTO game_collections (game_date, fee_per_player, players_paid, amount_collected, notes, recorded_by)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(game_date) DO UPDATE SET
                fee_per_player = excluded.fee_per_player,
                players_paid = excluded.players_paid,
                amount_collected = excluded.amount_collected,
                notes = excluded.notes,
                recorded_by = excluded.recorded_by
            """,
            (game_date, fee_per_player, players_paid, amount_collected, notes, current_user),
        )
        conn.commit()
        conn.close()

    return RedirectResponse(url="/finance", status_code=303)


@app.post("/finance/collection/delete/{collection_id}")
def delete_game_collection(collection_id: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM game_collections WHERE id = ?", (collection_id,))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/finance", status_code=303)


@app.post("/finance/expense/add")
async def add_club_expense(request: Request):
    current_user = get_current_user(request)
    if not current_user:
        return RedirectResponse(url="/login", status_code=303)

    form_data = await request.form()
    expense_date = (form_data.get("expense_date") or "").strip()
    title = (form_data.get("title") or "").strip()
    category = (form_data.get("category") or "Club Expense").strip()
    amount_raw = (form_data.get("amount") or "0").strip()
    notes = (form_data.get("notes") or "").strip() or None

    try:
        amount = int(round(float(amount_raw)))
    except ValueError:
        amount = 0

    if expense_date and title and amount > 0:
        conn = get_db_connection()
        conn.execute(
            """
            INSERT INTO club_expenses (expense_date, title, category, amount, notes, recorded_by)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (expense_date, title, category, amount, notes, current_user),
        )
        conn.commit()
        conn.close()

    return RedirectResponse(url="/finance", status_code=303)


@app.post("/finance/expense/delete/{expense_id}")
def delete_club_expense(expense_id: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM club_expenses WHERE id = ?", (expense_id,))
    conn.commit()
    conn.close()
    return RedirectResponse(url="/finance", status_code=303)