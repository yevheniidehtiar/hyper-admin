---
type: story
id: st-bench-06
title: "perf(auth): check the password hash off the event loop"
status: todo
priority: medium
assignee: null
labels:
  - planned
  - area:performance
  - size:M
estimate: null
epic_ref:
  id: ep-bench-01
created_at: 2026-12-04T12:00:00Z
updated_at: 2026-12-04T12:00:00Z
---

## Summary

Finding of the comparison benchmark (2026-12-02). With 20 users signing in at once, sign in takes 120 ms (p95) in
HyperAdmin and 57 to 66 ms in the five other tools. The built-in `SessionAuthBackend` checks the Argon2 hash on
the event loop, so sign-ins at the same moment wait for each other, and every other request of the worker waits too.

## Scenarios

**Scenario: a sign-in does not block other requests**
  Given an admin with the built-in session login
  When  a password is being checked
  Then  another request to the same worker is answered before the check ends

**Scenario: a wrong password is still rejected**
  Given a user with a known password
  When  the user signs in with another password
  Then  the login page is shown again with an error
  And   no session is created

## Notes

- Run the hash check in a worker thread (`anyio.to_thread.run_sync`); argon2-cffi releases the GIL.
- Check the same for password changes, MFA codes and the rate limiter path.
- Verify with `benchmarks/admin-comparison/run.py --functions sign_in --tools hyperadmin`.

## Acceptance criteria

- [ ] Both scenarios pass.
- [ ] Sign in at 20 users is within 10 % of the other FastAPI tools in the benchmark.
