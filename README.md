# Days Since Audit

Count calendar days since Massachusetts voters passed Question 1 on November 5, 2024. The bot posts once at 8 a.m. in `America/New_York` and serves a small health endpoint at `/`.

## Preview without credentials

Use Python 3.11 or newer with the IANA time zone database. From the repository root, run the following commands.

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r src/requirements.txt
.venv/bin/python src/days_since_audit_bot.py --dry-run
```

A preview prints the scheduled time and message. It does not contact X, start the web server or change the delivery database. Try both clock changes with an explicit UTC offset.

```bash
.venv/bin/python src/days_since_audit_bot.py --dry-run --at 2026-03-08T12:00:00+00:00
.venv/bin/python src/days_since_audit_bot.py --dry-run --at 2026-11-01T13:00:00+00:00
```

Both instants are 8 a.m. in New York. The service checks every 15 seconds during normal operation. It sends only during the 08:00 minute and skips missed days, so starting it at noon cannot trigger a catch-up post.

## Running the service

**Running without `--dry-run` enables public posting.** Use a single persistent service with write access to the intended X account. Keep credentials in your host's secret settings.

- Provide a valid OAuth 2.0 **user** access token in `X_USER_ACCESS_TOKEN` with posting permission. An app-only bearer token cannot post for a user. Your deployment must renew the token and restart the worker before it expires.
- Existing apps that still have OAuth 1.0a enabled can use `CONSUMER_KEY`, `CONSUMER_SECRET`, `ACCESS_TOKEN` and `ACCESS_TOKEN_SECRET`. An OAuth 2.0 user token takes precedence. See [X's authentication and migration guidance](https://docs.x.com/fundamentals/authentication/guides/v2-authentication-mapping).
- Set `AUDIT_STATE_PATH` to a file on a persistent local disk, such as `/data/audit-state.sqlite3`. Create its parent directory first. The default is `src/audit-state.sqlite3`. Ephemeral filesystems and workers with separate disks cannot share duplicate protection.
- Start the service with `.venv/bin/python src/days_since_audit_bot.py`. The web port defaults to `10000` and can be set with `PORT`. Importing the Flask app alone does not run the scheduler.

## Delivery history

SQLite claims the Eastern date **before** the [create post request](https://docs.x.com/x-api/posts/create-post). Workers sharing that file can make at most one attempt per date. Only a successful creation response with a post ID changes the row to `sent`.

A crash may leave a `pending` row. A timeout, rejection or missing receipt leaves an `unconfirmed` row. In either case the bot skips automatic retries because a response can be lost after publication. Check the account before any manual recovery. A failed attempt can leave that day without a post. The next date is independent.

Inspect recent attempts using a read-only SQLite session against the same file as the service.

```bash
sqlite3 -readonly "${AUDIT_STATE_PATH:-src/audit-state.sqlite3}" \
  'SELECT day, status, post_id FROM deliveries ORDER BY day DESC LIMIT 7;'
```

## Tests

```bash
.venv/bin/python -m unittest discover -s tests -v
```

The tests replace the HTTP transport and use temporary databases. They cover both time changes, restarts, overlapping workers, an interrupted request, error handling and previews.

## License

[MIT](LICENSE) © 2025–2026 Alex Fallah
