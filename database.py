import sqlite3

DB_NAME = "golf_handicap.db"

def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS players (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        hna_handicap REAL,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    
    # Safe migration check for existing databases
    cursor.execute("PRAGMA table_info(players)")
    columns = [col[1] for col in cursor.fetchall()]
    if "hna_handicap" not in columns:
        cursor.execute("ALTER TABLE players ADD COLUMN hna_handicap REAL")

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
    conn.execute("DELETE FROM players WHERE id = ?", (player_id,))
    conn.commit()
    conn.close()

def get_course_for_date(date_played: str):
    conn = get_db_connection()
    row = conn.execute("SELECT tee_id FROM rounds WHERE date_played = ? LIMIT 1", (date_played,)).fetchone()
    conn.close()
    return row['tee_id'] if row else None

def delete_external_round(ext_round_id: int):
    conn = get_db_connection()
    conn.execute("DELETE FROM external_rounds WHERE id = ?", (ext_round_id,))
    conn.commit()
    conn.close()