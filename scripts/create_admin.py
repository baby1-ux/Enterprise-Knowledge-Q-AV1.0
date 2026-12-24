"""正式环境首次初始化，交互创建独立的管理员账号。"""

import re
import sys
from getpass import getpass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.db.session import init_db, session_scope
from app.schemas.user import USERNAME_PATTERN
from app.services.auth_service import AuthService


def main():
    username = input("新管理员账号：").strip()
    if not re.fullmatch(USERNAME_PATTERN, username):
        raise SystemExit("账号需为 3~32 位中文、字母、数字或下划线")
    password = getpass("密码（12~64 位）：")
    if not 12 <= len(password) <= 64 or password != getpass("确认密码："):
        raise SystemExit("密码长度不符合要求或两次输入不一致")
    init_db()
    with session_scope() as db:
        auth = AuthService(db)
        if auth.get_user_by_username(username):
            raise SystemExit("该账号已存在，请使用新账号")
        auth.create_account(username, password, admin=True)
    print("已创建管理员账号")


if __name__ == "__main__":
    main()
