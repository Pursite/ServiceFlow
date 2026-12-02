import ast
from pathlib import Path


def test_business_applications_use_the_notification_application_boundary():
    apps = Path(__file__).resolve().parents[1] / "apps"
    accepted = {
        "apps.notifications.contracts",
        "apps.notifications.selectors",
        "apps.notifications.services",
    }
    rejected = []
    for app in ("accounts", "bookings", "catalog", "locations", "scheduling", "tenants"):
        for path in (apps / app).rglob("*.py"):
            if "migrations" in path.parts:
                continue
            root = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(root):
                if (
                    isinstance(node, ast.Attribute)
                    and isinstance(node.value, ast.Name)
                    and node.value.id == "settings"
                    and (
                        node.attr.startswith(("EMAIL_", "SMS_"))
                        or node.attr == "NOTIFICATION_PROVIDERS"
                    )
                ):
                    rejected.append((str(path.relative_to(apps)), node.lineno, node.attr))
                modules = (
                    [node.module or ""]
                    if isinstance(node, ast.ImportFrom)
                    else [alias.name for alias in node.names]
                    if isinstance(node, ast.Import)
                    else []
                )
                if isinstance(node, ast.ImportFrom) and node.module == "apps":
                    modules.extend(f"apps.{alias.name}" for alias in node.names)
                for module in modules:
                    if (
                        (module.startswith("apps.notifications") and module not in accepted)
                        or module.split(".")[0] in {"twilio", "smtplib", "environ", "dotenv"}
                        or module == "config.local_env"
                    ):
                        rejected.append((str(path.relative_to(apps)), node.lineno, module))
    assert rejected == []
