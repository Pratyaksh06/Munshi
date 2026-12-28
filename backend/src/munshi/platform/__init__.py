"""Infrastructure every other package stands on: settings and preferences, the encrypted
database and its models and migrations, secrets, backups, and logging.

Nothing here knows what a transaction is. (This package is ``munshi.platform``; it is not the
standard library's ``platform``, which is only ever imported by its absolute name.)
"""
