from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from django.conf import settings
from django.contrib.sessions.models import Session


class IdleSessionTimeoutTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_superuser(username='idle_test', password='test-password', email='idle@example.com')
        self.client.force_login(self.user)
        self.client.get('/dashboard/')

    def age(self, seconds):
        session = self.client.session
        session['last_activity_at'] = timezone.now().timestamp() - seconds
        session.save()

    def test_cookie_lifetime(self):
        self.assertEqual(settings.SESSION_COOKIE_AGE, 1800)
        session = Session.objects.get(session_key=self.client.session.session_key)
        self.assertLessEqual((session.expire_date - timezone.now()).total_seconds(), 1800)

    def test_idle_29_minutes_refreshes(self):
        self.age(1740)
        self.assertEqual(self.client.get('/dashboard/').status_code, 200)
        self.assertLess(timezone.now().timestamp() - self.client.session['last_activity_at'], 5)

    def test_idle_30_minutes_logs_out(self):
        self.age(1800)
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_idle_31_minutes_logs_out_and_invalidates_old_session(self):
        self.age(1860)
        key = self.client.session.session_key
        self.assertEqual(self.client.get('/dashboard/').status_code, 302)
        self.assertFalse(Session.objects.filter(session_key=key).exists())

    def test_active_session_survives_multiple_intervals(self):
        for _ in range(3):
            self.age(1200)
            self.assertEqual(self.client.get('/dashboard/').status_code, 200)

    def test_anonymous_request_does_not_create_activity(self):
        self.client.logout()
        self.client.get('/login/')
        self.assertNotIn('last_activity_at', self.client.session)
