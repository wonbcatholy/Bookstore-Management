"""Enforce an inactivity timeout for authenticated sessions."""
from django.conf import settings
from django.contrib.auth import logout
from time import time


class IdleSessionTimeoutMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.user.is_authenticated:
            now = time()
            last = request.session.get('last_activity_at')
            if last is not None and now - last >= settings.SESSION_IDLE_TIMEOUT:
                logout(request)
            else:
                request.session['last_activity_at'] = now
        response = self.get_response(request)
        # Login can occur during the view, after the initial check.
        if request.user.is_authenticated and 'last_activity_at' not in request.session:
            request.session['last_activity_at'] = time()
        return response
