import os
import sqlite3
import psycopg
from psycopg.rows import dict_row

DB_NAME = "golf_handicap.db"
DATABASE_URL = os.getenv("DATABASE_URL", "").strip()


def _is_postgres() -> bool:
    return bool(DATABASE_URL)


class _CompatConnection:
    """Thin wrapper so existing conn.execute(...) calls work on both SQLite and Postgres."""

    def __init__(self, conn, is_pg: bool):
        self._conn = conn
        self.is_pg = is_pg

    def _adapt_sql(self, sql: str) -> str:
        if not self.is_pg:
            return sql
        return sql.replace("?", "%s")

    def execute(self, sql: str, params=()):
        cur = self._conn.cursor()
        cur.execute(self._adapt_sql(sql), params)
        return cur

    def commit(self):
        self._conn.commit()

    def close(self):
        self._conn.close()

    def cursor(self):
        return self._conn.cursor()


def get_db_connection():
    if _is_postgres():
        conn = psycopg.connect(DATABASE_URL, row_factory=dict_row)
        return _CompatConnection(conn, is_pg=True)

    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return _CompatConnection(conn, is_pg=False)


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()
    is_pg = conn.is_pg

    id_col = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    ts_default = "CURRENT_TIMESTAMP"

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS players (
        id {id_col},
        name TEXT NOT NULL,
        hna_handicap REAL,
        email TEXT,
        phone TEXT,
        home_club TEXT,
        member_role TEXT NOT NULL DEFAULT 'Member',
        status TEXT NOT NULL DEFAULT 'Active',
        joined_date TEXT,
        notes TEXT,
        created_at TIMESTAMP DEFAULT {ts_default}
    )
    """)

    if is_pg:
        player_migrations = {
            "hna_handicap": "ALTER TABLE players ADD COLUMN IF NOT EXISTS hna_handicap REAL",
            "email": "ALTER TABLE players ADD COLUMN IF NOT EXISTS email TEXT",
            "phone": "ALTER TABLE players ADD COLUMN IF NOT EXISTS phone TEXT",
            "home_club": "ALTER TABLE players ADD COLUMN IF NOT EXISTS home_club TEXT",
            "member_role": "ALTER TABLE players ADD COLUMN IF NOT EXISTS member_role TEXT NOT NULL DEFAULT 'Member'",
            "status": "ALTER TABLE players ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'Active'",
            "joined_date": "ALTER TABLE players ADD COLUMN IF NOT EXISTS joined_date TEXT",
            "notes": "ALTER TABLE players ADD COLUMN IF NOT EXISTS notes TEXT",
            "created_at": f"ALTER TABLE players ADD COLUMN IF NOT EXISTS created_at TIMESTAMP DEFAULT {ts_default}",
        }
        for ddl in player_migrations.values():
            cursor.execute(ddl)
    else:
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
            "created_at": f"ALTER TABLE players ADD COLUMN created_at TIMESTAMP DEFAULT {ts_default}",
        }
        for col_name, ddl in player_migrations.items():
            if col_name not in existing_player_cols:
                cursor.execute(ddl)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS courses (
        id {id_col},
        course_name TEXT NOT NULL,
        location TEXT
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS tees (
        id {id_col},
        course_id INTEGER,
        tee_name TEXT NOT NULL,
        course_rating REAL NOT NULL,
        slope_rating INTEGER NOT NULL,
        par INTEGER NOT NULL,
        FOREIGN KEY (course_id) REFERENCES courses (id) ON DELETE CASCADE
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS holes (
        id {id_col},
        tee_id INTEGER,
        hole_number INTEGER NOT NULL,
        par INTEGER NOT NULL,
        stroke_index INTEGER NOT NULL,
        FOREIGN KEY (tee_id) REFERENCES tees (id) ON DELETE CASCADE
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS rounds (
        id {id_col},
        player_id INTEGER,
        tee_id INTEGER,
        date_played TEXT NOT NULL,
        gross_score INTEGER NOT NULL,
        adjusted_gross_score INTEGER NOT NULL,
        score_differential REAL NOT NULL,
        FOREIGN KEY (player_id) REFERENCES players (id) ON DELETE CASCADE,
        FOREIGN KEY (tee_id) REFERENCES tees (id) ON DELETE CASCADE
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS hole_scores (
        id {id_col},
        round_id INTEGER,
        hole_number INTEGER NOT NULL,
        strokes INTEGER NOT NULL,
        adjusted_strokes INTEGER NOT NULL,
        FOREIGN KEY (round_id) REFERENCES rounds (id) ON DELETE CASCADE
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS external_rounds (
        id {id_col},
        player_id INTEGER,
        date_played TEXT NOT NULL,
        course_name TEXT NOT NULL,
        gross_score INTEGER NOT NULL,
        course_rating REAL NOT NULL,
        slope_rating INTEGER NOT NULL,
        score_differential REAL NOT NULL,
        FOREIGN KEY (player_id) REFERENCES players (id) ON DELETE CASCADE
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS game_points (
        id {id_col},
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
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS club_games (
        id {id_col},
        title TEXT NOT NULL,
        game_date TEXT NOT NULL,
        tee_time TEXT NOT NULL,
        course_name TEXT NOT NULL,
        tee_id INTEGER,
        format_type TEXT NOT NULL DEFAULT 'Medal / Stableford',
        notes TEXT,
        FOREIGN KEY (tee_id) REFERENCES tees (id) ON DELETE SET NULL
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS game_collections (
        id {id_col},
        game_date TEXT NOT NULL UNIQUE,
        fee_per_player INTEGER NOT NULL DEFAULT 50,
        players_paid INTEGER NOT NULL DEFAULT 0,
        amount_collected INTEGER NOT NULL DEFAULT 0,
        notes TEXT,
        recorded_by TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute(f"""
    CREATE TABLE IF NOT EXISTS club_expenses (
        id {id_col},
        expense_date TEXT NOT NULL,
        title TEXT NOT NULL,
        category TEXT NOT NULL DEFAULT 'Club Expense',
        amount INTEGER NOT NULL,
        notes TEXT,
        recorded_by TEXT,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    """)

    cursor.execute("""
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
    """)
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
        (gross_score, adjusted_gross_score, score_differential, round_id),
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