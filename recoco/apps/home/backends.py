from sesame.backends import ModelBackend as SesameModelBackend

from .bots import is_bot


class NoBotSesameBackend(SesameModelBackend):
    """Magic links (sesame) is for humans only: a bot authenticates with its API
    key."""

    def user_can_authenticate(self, user):
        return super().user_can_authenticate(user) and not is_bot(user.pk)
