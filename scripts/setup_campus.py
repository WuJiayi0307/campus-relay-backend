"""Add campus columns and idempotently import Tongzhou locations."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
DATA_FILE = ROOT / "sql" / "locations-tongzhou.json"
sys.path.insert(0, str(ROOT))

from app.config import Settings
from app.mysql_store import connect


def column_exists(cursor, table, column):
    cursor.execute("""SELECT 1 FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND COLUMN_NAME=%s""",
        (table, column))
    return cursor.fetchone() is not None


def apply_campus(settings):
    locations = json.loads(DATA_FILE.read_text(encoding="utf-8"))
    if not isinstance(locations, list) or len(locations) != 60:
        raise RuntimeError("通州地点种子文件必须包含 60 个地点")
    with connect(settings) as connection, connection.cursor() as cursor:
        if not column_exists(cursor, "Location", "campus"):
            cursor.execute("""ALTER TABLE `Location`
                ADD COLUMN campus VARCHAR(16) NOT NULL DEFAULT 'zhongguancun' AFTER location_type""")
        if not column_exists(cursor, "Location", "zone"):
            cursor.execute("ALTER TABLE `Location` ADD COLUMN zone VARCHAR(16) NULL AFTER campus")
        if not column_exists(cursor, "Task", "campus"):
            cursor.execute("""ALTER TABLE `Task`
                ADD COLUMN campus VARCHAR(16) NOT NULL DEFAULT 'zhongguancun' AFTER publisher_id""")
        cursor.execute("""SELECT 1 FROM information_schema.STATISTICS
            WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='Task'
              AND INDEX_NAME='task_campus_status_key'""")
        if cursor.fetchone() is None:
            cursor.execute("""CREATE INDEX task_campus_status_key
                ON `Task` (campus, status, deadline)""")

        for location in locations:
            cursor.execute("""INSERT INTO `Location`
                (location_id, name, longitude, latitude, location_type, campus, zone, description)
                VALUES (%s, %s, %s, %s, %s, 'tongzhou', %s, %s)
                ON DUPLICATE KEY UPDATE name=VALUES(name), longitude=VALUES(longitude),
                    latitude=VALUES(latitude), location_type=VALUES(location_type),
                    campus='tongzhou', zone=VALUES(zone), description=VALUES(description)""",
                (location["id"], location["name"], location["lon"], location["lat"],
                 location["type"], location.get("zone"), location.get("desc") or ""))
            for alias in location.get("aliases", []):
                cursor.execute("""INSERT IGNORE INTO `LocationAlias` (location_id, alias)
                    VALUES (%s, %s)""", (location["id"], alias))
        connection.commit()
    return len(locations)


def main():
    imported = apply_campus(Settings.from_env())
    print(f"校区结构已就绪，通州地点 {imported} 个")


if __name__ == "__main__":
    main()
