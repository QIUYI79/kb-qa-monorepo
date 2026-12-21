"""scripts/seed: 两个租户各一个用户，供登录与越权测试。幂等。"""
from app.core.security import hash_password
from app.db.models import Tenant, User
from app.db.session import SessionLocal, init_db


def main() -> None:
    init_db()
    db = SessionLocal()
    try:
        existing = db.query(User).all()
        if existing:
            print("已有用户，跳过:", [(u.username, u.id, u.tenant_id) for u in existing])
            return
        for tname, uname in [("租户A", "alice"), ("租户B", "bob")]:
            t = Tenant(name=tname)
            db.add(t)
            db.flush()                      # 拿到 t.id，再建 user
            db.add(User(tenant_id=t.id, username=uname,
                        password_hash=hash_password("123456"), role="member"))
        db.commit()
        print("seeded:", [(u.username, u.id, u.tenant_id) for u in db.query(User).all()])
    finally:
        db.close()


if __name__ == "__main__":
    main()
