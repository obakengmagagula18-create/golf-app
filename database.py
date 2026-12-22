import sqlite3

DB_NAME = "golf_handicap.db"


def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS players (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        hna_handicap REAL,
        email TEXT,
        phone TEXT,
        home_club TEXT,
        member_role TEXT NOT NULL DEFAULT 'Member',
        status TEXT NOT NULL DEFAULT 'Active',
        joined_date TEXT,
        notes TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')

    existing_player_cols = {
        row["name"] for row in cursor.execute("PRAGMA table_info(players)").fetchall()
    }
    player_migrations = {
        "hna_handicap": "ALTER TABLE players ADD COLUMN hna_handicap REAL",
        "email": "ALTER TABLE players ADD COLUMN email TEXT",
        "phone": "ALTER TABLE players ADD COLUMN phone TEXT",
        "home_club": "ALTER TABLE players ADD COLUMN home_club TEXT",
        "member_role": "ALTER TABLE players ADD COLUMN member_role TEXT NOT NULL DEFAULT 'Member'",
        "status": "ALTER TABLE players ADD COLUMN status TEXT NOT NULL DEFAULT 'Active'",
        "joined_date": "ALTER TABLE players ADD COLUMN joined_date TEXT",
        "notes": "ALTER TABLE players ADD COLUMN notes TEXT",
        "created_at": "ALTER TABLE players ADD COLUMN created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP",
    }
    for col_name, ddl in player_migrations.items():
        if col_name not in existing_player_cols:
            cursor.execute(ddl)

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS courses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        course_name TEXT NOT NULL,
        location TEXT
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS tees (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        course_id INTEGER,
        tee_name TEXT NOT NULL,
        course_rating REAL NOT NULL,
        slope_rating INTEGER NOT NULL,
        par INTEGER NOT NULL,
        FOREIGN KEY (course_id) REFERENCES courses (id) ON DELETE CASCADE
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS holes (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        tee_id INTEGER,
        hole_number INTEGER NOT NULL,
        par INTEGER NOT NULL,
        stroke_index INTEGER NOT NULL,
        FOREIGN KEY (tee_id) REFERENCES tees (id) ON DELETE CASCADE
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS rounds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        player_id INTEGER,
        tee_id INTEGER,
        date_played TEXT NOT NULL,
        gross_score INTEGER NOT NULL,
        adjusted_gross_score INTEGER NOT NULL,
        score_differential REAL NOT NULL,
        FOREIGN KEY (player_id) REFERENCES players (id) ON DELETE CASCADE,
        FOREIGN KEY (tee_id) REFERENCES tees (id) ON DELETE CASCADE
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS hole_scores (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        round_id INTEGER,
        hole_number INTEGER NOT NULL,
        strokes INTEGER NOT NULL,
        adjusted_strokes INTEGER NOT NULL,
        FOREIGN KEY (round_id) REFERENCES rounds (id) ON DELETE CASCADE
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS external_rounds (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        player_id INTEGER,
        date_played TEXT NOT NULL,
        course_name TEXT NOT NULL,
        gross_score INTEGER NOT NULL,
        course_rating REAL NOT NULL,
        slope_rating INTEGER NOT NULL,
        score_differential REAL NOT NULL,
        FOREIGN KEY (player_id) REFERENCES players (id) ON DELETE CASCADE
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS game_points (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        game_date TEXT NOT NULL,
        tee_id INTEGER,
        player_id INTEGER NOT NULL,
        finish_position INTEGER,
        points_earned INTEGER NOT NULL DEFAULT 0,
        attended INTEGER NOT NULL DEFAULT 1,
        UNIQUE(game_date, player_id),
        FOREIGN KEY (tee_id) REFERENCES tees (id) ON DELETE SET NULL,
        FOREIGN KEY (player_id) REFERENCES players (id) ON DELETE CASCADE
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS club_games (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        game_date TEXT NOT NULL,
        tee_time TEXT NOT NULL,
        course_name TEXT NOT NULL,
        tee_id INTEGER,
        format_type TEXT NOT NULL DEFAULT 'Medal / Stableford',
        notes TEXT,
        FOREIGN KEY (tee_id) REFERENCES tees (id) ON DELETE SET NULL
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS game_collections (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        game_date TEXT NOT NULL UNIQUE,
        fee_per_player INTEGER NOT NULL DEFAULT 50,
        players_paid INTEGER NOT NULL DEFAULT 0,
        amount_collected INTEGER NOT NULL DEFAULT 0,
        notes TEXT,
        recorded_by TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS club_expenses (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        expense_date TEXT NOT NULL,
        title TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'Club Expense',
        amount INTEGER NOT NULL,
        notes TEXT,
        recorded_by TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    ''')

    cursor.execute('''
    CREATE TABLE IF NOT EXISTS gameday_plans (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        game_date TEXT,
        first_tee_time TEXT NOT NULL DEFAULT '07:30',
        tee_interval_mins INTEGER NOT NULL DEFAULT 10,
        tee_id INTEGER,
        allowance INTEGER NOT NULL DEFAULT 95,
        game_format TEXT NOT NULL DEFAULT 'Individual Stableford',
        scoring_notes TEXT,
        ntp_holes TEXT,
        longest_drive_hole TEXT,
        side_contests TEXT,
        club_announcements TEXT,
        roster_json TEXT,
        updated_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    conn.commit()
    conn.close()


def delete_round(round_id: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM hole_scores WHERE round_id = ?", (round_id,))
    conn.execute("DELETE FROM rounds WHERE id = ?", (round_id,))
    conn.commit()
    conn.close()


def update_round(round_id: int, gross_score: int, adjusted_gross_score: int, score_differential: float):
    conn = get_db_connection()
    conn.execute(
        "UPDATE rounds SET gross_score = ?, adjusted_gross_score = ?, score_differential = ? WHERE id = ?",
        (gross_score, adjusted_gross_score, score_differential, round_id)
    )
    conn.commit()
    conn.close()


def update_player_name(player_id: int, new_name: str):
    conn = get_db_connection()
    conn.execute("UPDATE players SET name = ? WHERE id = ?", (new_name, player_id))
    conn.commit()
    conn.close()


def delete_player(player_id: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM hole_scores WHERE round_id IN (SELECT id FROM rounds WHERE player_id = ?)", (player_id,))
    conn.execute("DELETE FROM rounds WHERE player_id = ?", (player_id,))
    conn.execute("DELETE FROM external_rounds WHERE player_id = ?", (player_id,))
    conn.execute("DELETE FROM game_points WHERE player_id = ?", (player_id,))
    conn.execute("DELETE FROM players WHERE id = ?", (player_id,))
    conn.commit()
    conn.close()


def get_course_for_date(date_played: str):
    conn = get_db_connection()
    row = conn.execute("SELECT tee_id FROM rounds WHERE date_played = ? LIMIT 1", (date_played,)).fetchone()
    conn.close()
    return row["tee_id"] if row else None

def get_course_id_for_date(date_played: str):
    conn = get_db_connection()
    row = conn.execute(
        """
        SELECT tees.course_id
        FROM rounds
        JOIN tees ON rounds.tee_id = tees.id
        WHERE rounds.date_played = ?
        LIMIT 1
        """,
        (date_played,),
    ).fetchone()
    conn.close()
    return row["course_id"] if row else None

def delete_external_round(ext_round_id: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM external_rounds WHERE id = ?", (ext_round_id,))
    conn.commit()
    conn.close()