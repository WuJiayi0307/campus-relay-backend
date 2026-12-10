"""Initialize an empty database from the supplied bundle and apply backend migrations."""
import argparse
from dataclasses import replace
from getpass import getpass
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pymysql.constants import CLIENT

from app.config import Settings
from app.mysql_store import TABLES, connect


def import_bundle(settings):
    if re.fullmatch(r"[A-Za-z0-9_]{1,64}", settings.mysql_database) is None:
        raise ValueError("数据库名必须由字母、数字或下划线组成")
    with connect(settings, use_database=False, autocommit=True, client_flag=CLIENT.MULTI_STATEMENTS) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT COUNT(*) AS n FROM information_schema.TABLES WHERE TABLE_SCHEMA=%s",
                           (settings.mysql_database,))
            if cursor.fetchone()["n"]:
                raise RuntimeError(f"{settings.mysql_database} 已包含业务对象，首次导入请使用一个空库")
            script = (settings.data_path() / "import_mysql.sql").read_text(encoding="utf-8-sig")
            script = re.sub(r"^(CREATE DATABASE IF NOT EXISTS|USE) `ruc_campus`",
                            lambda match: f"{match[1]} `{settings.mysql_database}`", script, flags=re.M)
            cursor.execute(script)
            while cursor.nextset():
                pass


def table_columns(cursor, table):
    cursor.execute("""SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
        WHERE TABLE_SCHEMA=DATABASE() AND LOWER(TABLE_NAME)=%s""", (table,))
    return {row["name"] for row in cursor.fetchall()}


def remove_wallet(cursor, existing):
    appeal_columns = table_columns(cursor, "appeal")
    if "task_id" not in appeal_columns:
        cursor.execute("ALTER TABLE `Appeal` ADD COLUMN task_id BIGINT NULL")

    if "target_transaction_id" in appeal_columns:
        cursor.execute("""UPDATE `Appeal` a
            LEFT JOIN `Transaction` tx ON tx.transaction_id=a.target_transaction_id
            LEFT JOIN `AcceptanceCredit` ac ON ac.credit_ledger_id=a.target_credit_ledger_id
            LEFT JOIN `ReviewCredit` rc ON rc.credit_ledger_id=a.target_credit_ledger_id
            LEFT JOIN `Review` r ON r.review_id=rc.review_id
            LEFT JOIN `TaskAcceptance` ta ON ta.acceptance_id=COALESCE(ac.acceptance_id,r.acceptance_id)
            SET a.task_id=COALESCE(tx.task_id,ta.task_id) WHERE a.task_id IS NULL""")

        cursor.execute("""SELECT DISTINCT CONSTRAINT_NAME AS name
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA=DATABASE() AND LOWER(TABLE_NAME)='transaction'
              AND LOWER(REFERENCED_TABLE_NAME)='appeal'""")
        for row in cursor.fetchall():
            name = row["name"].replace("`", "``")
            cursor.execute(f"ALTER TABLE `Transaction` DROP FOREIGN KEY `{name}`")

        cursor.execute("DROP TABLE IF EXISTS `BackendAppealDecision`, `AppealCredit`")
        cursor.execute("DELETE FROM `Appeal` WHERE task_id IS NULL")
        cursor.execute("UPDATE `Appeal` SET status='APPROVED' WHERE status='PENDING_COMPENSATION'")

        cursor.execute("""SELECT DISTINCT CONSTRAINT_NAME AS name
            FROM information_schema.KEY_COLUMN_USAGE
            WHERE TABLE_SCHEMA=DATABASE() AND LOWER(TABLE_NAME)='appeal'
              AND COLUMN_NAME IN ('target_transaction_id','target_credit_ledger_id')
              AND REFERENCED_TABLE_NAME IS NOT NULL""")
        changes = ["DROP FOREIGN KEY `" + row["name"].replace("`", "``") + "`" for row in cursor.fetchall()]
        cursor.execute("""SELECT tc.CONSTRAINT_NAME AS name, cc.CHECK_CLAUSE AS clause
            FROM information_schema.TABLE_CONSTRAINTS tc
            JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA
              AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
            WHERE tc.TABLE_SCHEMA=DATABASE() AND LOWER(tc.TABLE_NAME)='appeal' AND tc.CONSTRAINT_TYPE='CHECK'""")
        for row in cursor.fetchall():
            if any(field in row["clause"] for field in ("target_transaction_id", "target_credit_ledger_id", "PENDING_COMPENSATION")):
                changes.append("DROP CHECK `" + row["name"].replace("`", "``") + "`")
        changes.extend([
            "DROP COLUMN target_transaction_id", "DROP COLUMN target_credit_ledger_id",
            "MODIFY task_id BIGINT NOT NULL",
            "ADD CONSTRAINT backend_appeal_task FOREIGN KEY (task_id) REFERENCES `Task`(task_id)",
            "ADD CONSTRAINT backend_appeal_status CHECK (status IN ('PENDING','APPROVED','REJECTED'))",
        ])
        cursor.execute("ALTER TABLE `Appeal` " + ", ".join(changes))

    if "backendidempotency" in existing:
        cursor.execute("""DELETE FROM `BackendIdempotency`
            WHERE JSON_CONTAINS_PATH(result,'one','$.target_transaction_id','$.target_credit_ledger_id')""")
    cursor.execute("DROP VIEW IF EXISTS `StudentAccount`")
    cursor.execute("DROP TABLE IF EXISTS `CurrencyLedger`")
    cursor.execute("DROP TABLE IF EXISTS `Transaction`")


def migrate(settings, *, remove_legacy_wallet=False):
    with connect(settings, autocommit=True) as connection, connection.cursor() as cursor:
        cursor.execute("SELECT TABLE_NAME AS name FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE()")
        existing = {row["name"].casefold() for row in cursor.fetchall()}
        required = {spec[0].casefold() for spec in TABLES.values() if not spec[0].startswith("Backend")}
        if missing := required - existing:
            raise RuntimeError(f"数据库缺少 V3.1 核心表：{', '.join(sorted(missing))}")
        if {"transaction", "currencyledger", "studentaccount", "appealcredit", "backendappealdecision"} & existing:
            if not remove_legacy_wallet:
                raise RuntimeError("此库仍有旧钱包。备份并停止服务后，使用 --remove-legacy-wallet 迁移")
            remove_wallet(cursor, existing)

        cursor.execute("""SELECT COLUMN_NAME AS name FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA=DATABASE() AND LOWER(TABLE_NAME)='item'""")
        if "quantity" not in {row["name"] for row in cursor.fetchall()}:
            cursor.execute("ALTER TABLE `Item` ADD COLUMN quantity INT NOT NULL DEFAULT 1 CHECK (quantity > 0)")
        cursor.execute("""CREATE OR REPLACE VIEW `ItemPackageCount` AS
            SELECT p.package_id, p.task_id, SUM(i.quantity) AS item_count,
                   COUNT(DISTINCT i.category) AS category_count
            FROM `ItemPackage` p JOIN `Item` i ON p.package_id=i.package_id
            GROUP BY p.package_id,p.task_id""")

        cursor.execute("""SELECT tc.CONSTRAINT_NAME AS name, cc.CHECK_CLAUSE AS clause
            FROM information_schema.TABLE_CONSTRAINTS tc
            JOIN information_schema.CHECK_CONSTRAINTS cc ON cc.CONSTRAINT_SCHEMA=tc.CONSTRAINT_SCHEMA
              AND cc.CONSTRAINT_NAME=tc.CONSTRAINT_NAME
            WHERE tc.TABLE_SCHEMA=DATABASE() AND LOWER(tc.TABLE_NAME)='taskacceptance'
              AND tc.CONSTRAINT_TYPE='CHECK'""")
        for row in cursor.fetchall():
            if "PUBLISHER_CANCEL" not in row["clause"] or "PUBLISHER_RELEASE" in row["clause"]:
                continue
            name = row["name"].replace("`", "``")
            cursor.execute(f"""ALTER TABLE `TaskAcceptance` DROP CHECK `{name}`,
                ADD CONSTRAINT backend_acceptance_end_type CHECK (
                    end_type IS NULL OR end_type IN ('COMPLETED', 'AGENT_WITHDRAW', 'PUBLISHER_CANCEL',
                                                     'PUBLISHER_RELEASE', 'TIMEOUT', 'ADMIN_TERMINATE'))""")

        # Retain client and server event ordering for newly written timestamps.
        cursor.execute("""SELECT TABLE_NAME AS tab, COLUMN_NAME AS col, IS_NULLABLE AS nullable
            FROM information_schema.COLUMNS
            WHERE TABLE_SCHEMA=DATABASE() AND DATA_TYPE='datetime' AND DATETIME_PRECISION=0""")
        dates = {}
        for row in cursor.fetchall():
            if row["tab"].casefold() in required:
                column = row["col"].replace("`", "``")
                nullability = "NULL" if row["nullable"] == "YES" else "NOT NULL"
                dates.setdefault(row["tab"], []).append(f"MODIFY `{column}` DATETIME(6) {nullability}")
        for table, changes in dates.items():
            cursor.execute(f"ALTER TABLE `{table}` " + ", ".join(changes))

        for filename in ("backend_mysql.sql", "admin_students.sql", "credit_and_notifications.sql"):
            auxiliary_sql = (ROOT / "sql" / filename).read_text(encoding="utf-8")
            for statement in auxiliary_sql.split(";"):
                if statement.strip():
                    cursor.execute(statement)

    from scripts.setup_campus import apply_campus
    apply_campus(settings)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--import-data", action="store_true", help="import original SQL into an empty database first")
    parser.add_argument("--remove-legacy-wallet", action="store_true",
                        help="remove wallet tables and convert related appeals in an existing database")
    parser.add_argument("--ask-password", action="store_true", help="prompt for MySQL password for setup")
    args = parser.parse_args()
    settings = Settings.from_env()
    if args.ask_password:
        settings = replace(settings, mysql_password=getpass("MySQL password: "))
    if args.import_data:
        import_bundle(settings)
    migrate(settings, remove_legacy_wallet=args.import_data or args.remove_legacy_wallet)
    print(f"MySQL setup complete: {settings.mysql_database}")


if __name__ == "__main__":
    main()
