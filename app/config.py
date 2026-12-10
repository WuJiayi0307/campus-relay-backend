from dataclasses import dataclass, field
from pathlib import Path
import os


@dataclass(frozen=True)
class Settings:
    demo_mode: bool = True
    token_hours: int = 8760
    cors_origins: tuple[str, ...] = ("http://localhost:5173", "http://127.0.0.1:5173",
                                      "http://localhost:3000", "http://127.0.0.1:3000")
    admin_username: str | None = None
    admin_password: str | None = field(default=None, repr=False)
    storage: str = "memory"
    mysql_host: str = "127.0.0.1"
    mysql_port: int = 3306
    mysql_database: str = "ruc_campus"
    mysql_user: str = "root"
    mysql_password: str | None = field(default=None, repr=False)
    dataset_dir: Path | None = None

    def data_path(self):
        if self.dataset_dir:
            return self.dataset_dir
        parent = Path(__file__).resolve().parents[2]
        return parent / "ruc_campus_mysql_clean(1)" / "ruc_campus_mysql"

    @classmethod
    def from_env(cls):
        defaults = cls()
        return cls(
            demo_mode=os.getenv("DEMO_MODE", "true").lower() == "true",
            token_hours=int(os.getenv("TOKEN_HOURS", "8760")),
            cors_origins=tuple(x.strip() for x in os.getenv(
                "CORS_ORIGINS", ",".join(defaults.cors_origins)).split(",") if x.strip()),
            admin_username=os.getenv("ADMIN_USERNAME"),
            admin_password=os.getenv("ADMIN_PASSWORD"),
            storage=os.getenv("APP_STORAGE", "memory").lower(),
            mysql_host=os.getenv("MYSQL_HOST", "127.0.0.1"),
            mysql_port=int(os.getenv("MYSQL_PORT", "3306")),
            mysql_database=os.getenv("MYSQL_DATABASE", "ruc_campus"),
            mysql_user=os.getenv("MYSQL_USER", "root"),
            mysql_password=os.getenv("MYSQL_PASSWORD"),
            dataset_dir=Path(os.environ["RUC_DATASET_DIR"]) if os.getenv("RUC_DATASET_DIR") else None,
        )

