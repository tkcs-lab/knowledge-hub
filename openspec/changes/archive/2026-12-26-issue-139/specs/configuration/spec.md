## ADDED Requirements

### Requirement: Bounded restart
After the restart request of the config watcher the system SHALL stop listening, let open requests finish for at most 10 seconds and then cut them off, let running jobs finish for at most 60 seconds, and exit with code 75 at most 90 seconds after the request whatever its clients, jobs or threads do.

#### Scenario: Restart without clients
- **WHEN** a valid change is confirmed and no request is open
- **THEN** kh serve exits with code 75 without waiting for the request limit

#### Scenario: Running request finishes
- **WHEN** a request that is open at the restart request ends within 10 seconds
- **THEN** its client receives the whole answer and kh serve exits with code 75

#### Scenario: Client that never finishes
- **WHEN** a client holds a hung call or a half-sent request open, or stops reading its answer
- **THEN** the connection is cut off after 10 seconds and kh serve exits with code 75

#### Scenario: Blocked thread
- **WHEN** a thread or a task of the process does not end
- **THEN** the process exits with code 75 after 90 seconds and says so on standard error
