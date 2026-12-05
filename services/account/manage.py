#!/usr/bin/env python
"""Django management entry point for the account service. / Hesap servisi Django yönetim giriş noktası."""

import os
import sys


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "account_service.settings")
    from django.core.management import execute_from_command_line

    execute_from_command_line(sys.argv)


if __name__ == "__main__":
    main()
