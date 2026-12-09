import app.models
from app import User, h
from app.util import Helper as H


class Admin(User, app.models.Base):
    def promote(self):
        h(1)
        H.run()
        app.models.Base().save()
        return self.load()


def main():
    u = User()
    u.save()
    return Admin().promote()


if __name__ == "__main__":
    main()
