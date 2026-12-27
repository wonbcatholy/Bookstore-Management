"""Custom password validators with complete Vietnamese error messages."""

from django.contrib.auth.password_validation import MinimumLengthValidator


class VietnameseMinimumLengthValidator(MinimumLengthValidator):
    """MinimumLengthValidator returning a Vietnamese too-short error message.

    Django 5.2's Vietnamese translation catalog translates the legacy
    ``%(min_length)d`` msgid while ``MinimumLengthValidator.get_error_message``
    formats ``%d``, causing the stock validator to fall back to English.
    """

    def get_error_message(self):
        return (
            f"Mật khẩu quá ngắn. Mật khẩu phải chứa ít nhất {self.min_length} ký tự."
        )
