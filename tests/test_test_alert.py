from types import SimpleNamespace

from app.models.alert_models import Region
from app.services.notification_center import NotificationPolicy
from app.services.notification_dispatcher import Effects, NotificationDispatcher


def test_marked_as_test_and_does_not_suppress_a_real_alert():
    posted = []
    dispatcher = NotificationDispatcher(
        NotificationPolicy(), lambda: SimpleNamespace(notifications_enabled=True),
        Effects(toast=lambda t: None, haptic=lambda: None,
                system_notify=lambda title, text, **kw: posted.append((title, kw)) or True))
    region = next(r for r in Region if r.value == "Київська область")
    assert dispatcher.test_alert([region])[0] == "system"
    assert posted[0][0].startswith("ТЕСТ") and posted[0][1]["critical"] is False
    assert dispatcher.alert_started([region]).announce
    assert posted[1][1]["notification_id"] != posted[0][1]["notification_id"]
