# Architecture Decision Records: Kerb

| | |
|---|---|
| **System** | Kerb, a free-floating car-sharing system for one city |
| **Course** | Advanced Software Architecture |
| **Author** | Bexultan Yerzhanov |
| **Version** | 1.0, 8 December 2026 |
| **Related document** | [SRS.md](SRS.md), the requirements. Identifiers such as FR-19 or QR-03 refer to it. |

## About these records

A record is written for a decision that is expensive to change later, or that a newcomer would question. Each record
has the same parts: context, drivers, options, decision, rationale, consequences, verification, relations.

Three rules apply to all of them:

1. **At least two real options.** An option that nobody would choose is not an option.
2. **Negative consequences are written down**, together with the moment at which the decision should be reconsidered.
3. **Verification is automatic wherever possible.** F01 to F19 are checks in `tests/test_architecture.py`, e1 to e7 are
   experiments in `bench.py`, and their results are in `bench.json`.

All measured values come from a prototype of the system built with the Python standard library and SQLite, on one
Windows 11 computer with 8 threads, on which all processes and the load generators ran together. They show relations.
They do not predict a production system, and they are measured again on the technology chosen here (see *Order of
implementation*).

## Overview

| Record | Decision | Main driver | Status |
|---|---|---|---|
| [ADR-01](#adr-01-architecture-style-microservices) | Architecture style: microservices | QR-03, ASM-01 | accepted |
| [ADR-02](#adr-02-service-boundaries-follow-the-rules-that-must-hold-at-once) | Service boundaries follow the rules that must hold at once | FR-09, QR-14 | accepted |
| [ADR-03](#adr-03-one-postgresql-database-and-one-role-per-service) | One PostgreSQL database and one role per service | QR-14, QR-11 | accepted |
| [ADR-04](#adr-04-a-trip-is-an-orchestrated-saga) | A trip is an orchestrated saga | QR-01, QR-17 | accepted |
| [ADR-05](#adr-05-stored-state-repeatable-steps-and-cancellation-marks) | Stored state, repeatable steps and cancellation marks | QR-01, QR-02 | accepted |
| [ADR-06](#adr-06-ending-a-trip-waits-only-for-the-lock) | Ending a trip waits only for the lock | G2, FR-19 | accepted |
| [ADR-07](#adr-07-events-through-an-outbox-relayed-to-redis-streams) | Events through an outbox, relayed to Redis Streams | FR-07, FR-22 | accepted |
| [ADR-08](#adr-08-the-map-is-a-read-model-in-redis) | The map is a read model in Redis | QR-10, QR-07 | accepted |
| [ADR-09](#adr-09-one-gateway-tokens-signed-by-accounts-an-internal-network) | One gateway, tokens signed by Accounts, an internal network | QR-12, QR-20 | accepted |
| [ADR-10](#adr-10-three-outcomes-time-limit-and-circuit-breaker-on-httpx) | Three outcomes, time limit and circuit breaker on httpx | QR-09, FR-36 | accepted |
| [ADR-11](#adr-11-card-data-and-money-only-in-payments) | Card data and money only in Payments | QR-11, CON-01 | accepted |
| [ADR-12](#adr-12-a-versioned-common-kit-and-names-from-the-container-network) | A versioned common kit and names from the container network | QR-14, QR-15 | accepted |
| [ADR-13](#adr-13-python-and-fastapi-for-every-service) | Python and FastAPI for every service | QR-14, QR-15 | accepted |
| [ADR-14](#adr-14-containers-started-with-docker-compose) | Containers, started with Docker Compose | QR-19, CON-05 | accepted |
| [ADR-15](#adr-15-observability-with-opentelemetry-prometheus-and-grafana) | Observability with OpenTelemetry, Prometheus and Grafana | QR-18, QR-17 | accepted |
| [ADR-16](#adr-16-tests-on-two-levels) | Tests on two levels | QR-15, QR-01 | accepted |

**Calls and events between the services**

```mermaid
flowchart TB
  C([Customer]) --> GW[Gateway]
  S([Staff]) --> GW
  GW --> AC[Accounts] & MA[Map x2] & FL[Fleet] & TR[Trips] & PR[Pricing] & PA[Payments] & DA[Damage]
  TR ==>|may drive?| AC
  TR ==>|tariff, price| PR
  TR ==>|hold, release, capture| PA
  TR ==>|take, untake, give back| FL
  FL -.->|CarChanged| MA
  TR -.->|TripStarted, TripEnded| DA
  DA -.->|SeriousDamage, DamageRepaired| FL
  PA -.->|CaptureFailed, DebtPaid| AC
  PA --> BK[(Payment provider)]
```

*Thick arrow: a call that waits for its answer. Dotted arrow: an event, delivered through Redis Streams.
How to read it: only Trips waits for other services, and no service that Trips waits for waits for another one.*

**Technology**

```mermaid
flowchart TB
  C([Customer, Staff]) -->|HTTPS| GW[Gateway: FastAPI, verifies tokens]
  GW -->|HTTP, internal network| SV[Accounts, Fleet, Pricing, Payments, Trips, Damage: FastAPI]
  GW --> MA[Map x2: FastAPI]
  SV -->|SQLAlchemy, psycopg| PG[(PostgreSQL: one database per service)]
  SV -->|outbox relay, consumer groups| RS[(Redis: streams)]
  MA -->|geospatial search| RG[(Redis: map)]
  GW -->|limits, withdrawn tokens| RL[(Redis: gateway)]
  SV & GW & MA -->|OTLP| OT[OpenTelemetry Collector]
  OT --> JG[Jaeger] & PM[Prometheus]
  PM --> GF[Grafana]
```

*The three Redis boxes are one Redis instance with separate key prefixes. Everything runs in containers started by
Docker Compose (ADR-14).*

**How the records depend on each other**

```mermaid
flowchart LR
  A1[01 style] --> A2[02 boundaries] --> A3[03 databases]
  A3 --> A4[04 saga] --> A5[05 repeatable steps]
  A3 --> A7[07 events] --> A8[08 map]
  A4 --> A6[06 end of a trip]
  A1 --> A9[09 gateway]
  A1 --> A10[10 calls] --> A5
  A2 --> A11[11 payments]
  A1 --> A12[12 kit]
  A13[13 Python, FastAPI] --> A12
  A13 --> A10
  A1 --> A14[14 containers] --> A15[15 observability]
  A12 --> A16[16 tests]
  A3 --> A16
  A7 --> A16
```

Reading the first row from left to right: the choice of separate services leads to separate databases, separate
databases take away the common transaction, and the saga with its repeatable steps is the price for that. Records 13 to
16 choose the tools. They change how the decisions are built, not what is decided.

---

## ADR-01 Architecture style: microservices

**Status:** accepted. **Date:** 1 December 2026.

**Context.** The system consists of parts that differ in every respect. The map is read constantly and may be slightly
old. Payments are rare, must be exact, and should be seen by few. Fleet depends on radio contact with cars. Tariffs are
changed by another department than damage reports. The operator employs several teams (ASM-01). The load, however, is
small: a peak of 0.69 trips per second for an average provider (SRS section 10).

**Decision drivers**
- QR-03: the failure of one part leaves the others usable, in particular the end of a trip.
- QR-14 and ASM-01: teams release independently.
- QR-01: money, car and record agree at all times of rest.
- QR-11: card data in as few places as possible.
- Effort of development and operation, response time.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Modular monolith, one database | one transaction makes QR-01 trivial, fastest, cheapest to operate | one process: a memory leak in the map stops the payments; one release for all teams; card data in the same process as everything else |
| B Few large services, one common database | separate processes, transactions still possible, moderate effort | the schema binds the teams together; the database remains one point of failure |
| C Purely event-driven services | best decoupling, very good scaling | nobody knows where a trip stands; a customer in front of a closed car needs an answer, not an event |
| D Microservices, one database each, calls where an answer is needed, events elsewhere | separate failure, separate release, separate data | no common transaction, more latency, most operating effort |

The options were rated from 1 (poor) to 5 (good). The weights follow the order of importance in SRS section 9.

| Criterion | Weight | A | B | C | D |
|---|:-:|:-:|:-:|:-:|:-:|
| Failure isolation (QR-03, QR-09) | 5 | 1 | 3 | 4 | 5 |
| Correctness of money and car (QR-01) | 5 | 5 | 4 | 2 | 3 |
| Independent release (ASM-01, QR-14) | 4 | 2 | 3 | 4 | 5 |
| Scope of card data (QR-11) | 3 | 2 | 3 | 4 | 5 |
| Independent scaling (QR-07, QR-10) | 3 | 1 | 3 | 5 | 5 |
| Ease of development | 3 | 5 | 4 | 2 | 2 |
| Response time (QR-04) | 2 | 5 | 4 | 2 | 3 |
| Ease of operation | 2 | 5 | 4 | 2 | 1 |
| **Weighted sum** (maximum 135) | | **82** | **93** | **87** | **104** |

**Decision.** Option D. Seven services (Accounts, Fleet, Pricing, Payments, Trips, Damage, Map) behind one gateway.

**Rationale.** The sum alone proves little, because weights are opinions. Two checks make it more reliable:

- *Removing a criterion.* If any single criterion is removed, D still has the highest sum. Without failure isolation, the
  lead shrinks to one point (79 to 78). The decision therefore rests on failure isolation.
- *Changing the situation.* For one small team, independent release and scaling have weight 1 and ease of operation has
  weight 5. Then the sums are A 89, **B 90**, C 71, D 82, and D loses. The decision therefore also rests on ASM-01.

The rating of D for correctness (3) is the weak point. ADR-04 and ADR-05 exist to compensate for it.

Two later decisions lower the cost that weighs most against D, the effort of operation: containers start and restart
all parts with one command (ADR-14), and traces show where a request spent its time (ADR-15). The rating was left
unchanged, so that the decision does not depend on them.

**Consequences**
- *Positive:* the failure of Accounts, Pricing, Payments, Damage or Map leaves the end of a trip and most other functions
  intact (e3). Card data is confined to one process. Each service has fewer than 250 lines.
- *Negative:* a start takes 9.5 ms instead of 0.8 ms in one database, about twelve times as long (e4). Nine processes
  have to be operated, together with PostgreSQL, Redis and four monitoring containers. Correctness needs a
  mechanism of its own instead of a transaction.
- *Reconsider if* ASM-01 is wrong. Because the services only know each other by messages, they can be joined into one
  process. The test environment already runs them this way (4.5 ms per start).

**Verification.** F01, F02, experiments e3 and e4.

**Related.** Leads to ADR-02, ADR-03, ADR-04, ADR-09, ADR-10, ADR-12, ADR-14. Risk: RSK-01.

---

## ADR-02 Service boundaries follow the rules that must hold at once

**Status:** accepted. **Date:** 1 December 2026.

**Context.** With separate databases, a rule can only be enforced immediately if all data it needs lies in one service.
A rule across services can only be enforced eventually. The boundaries therefore decide which rules are certain. The
critical question is where the reservation belongs: it is about a car, about a customer, and it precedes a trip.

**Decision drivers**
- FR-09 and FR-10: one car for one customer, one reservation per customer, immediately and under concurrency.
- BR-04: charge and damage are checked when reserving.
- QR-14: a change of one business rule touches one service.
- QR-11: card data apart from everything else.

**Options considered**

| Option | For | Against |
|---|---|---|
| A One service per data object (Car, Reservation, Customer, Trip, ...) | very small services, simple rule for cutting | reserving needs Car and Reservation together: a saga for the most frequent change, and a race between them |
| B One service per step of the customer (Search, Reserve, Drive, Pay) | follows the app | all four change the car; one table would have four owners |
| C One service per group of rules that must hold at once | each immediate rule is one local transaction | services differ in size; the cut needs knowledge of the business |

**Decision.** Option C.

| Service | Immediate rules | Changes when |
|---|---|---|
| Accounts | unique address, permission to drive | law, registration |
| Fleet | one car for one customer, one reservation per customer, charge, area, blocked cars | operation of the cars |
| Pricing | one valid tariff, price formula | every campaign |
| Payments | one hold and one charge per trip, debts | provider, accounting |
| Trips | one running trip per customer, permitted changes of state | process of a trip |
| Damage | a report has one state and one last driver | insurance, workshop |
| Map | none, it is a view | app |

The reservation is an attribute of the car in Fleet. Reserving is one conditional statement in one database.

**Rationale.** A reservation is created and ended far more often than a trip is started, and it is the only place where
customers really compete. In option A this competition would be spread over two services. In option C it is decided by
`UPDATE ... WHERE state='AVAILABLE'` and a unique index. Both work the same way in SQLite and in PostgreSQL. In
PostgreSQL, a second writer waits for the row lock of the first and then finds the condition no longer true, so it
changes nothing.

**Consequences**
- *Positive:* 30 simultaneous customers for one car are decided correctly by the database. A change of the tariff formula
  touches 63 lines of one file.
- *Negative:* the number of debts exists twice (Payments owns it, Accounts copies it). For a fraction of a second, a
  debtor can still start a trip. BR-05 limits this loss (RSK-07).
- *Negative:* the minimum charge is known to Fleet (rule) and Map (display). A different value would only lead to a
  refused reservation, never to a wrong one.
- *Reconsider if* two services are regularly changed together. This would be a sign that a boundary is in the wrong place.

**Verification.** F01, F02, `test_thirty_people_want_one_car`, `test_one_reservation_per_person`.

**Related.** Follows ADR-01, leads to ADR-03 and ADR-11.

---

## ADR-03 One PostgreSQL database and one role per service

**Status:** accepted. **Date:** 8 December 2026.

**Context.** Services that share tables share every change of these tables. Services that share a database server share
its failures and its load. A separate SQLite file per service would make every forbidden access impossible, but
SQLite allows one writer per file, so no service could run a second instance that writes (RSK-02, RSK-03), and a
backup of all services would not be taken at one moment.

**Decision drivers**
- QR-14: a schema can be changed without asking other teams.
- QR-11: no query from outside Payments reaches the table of card tokens.
- QR-03: the overload or damage of one database stays in one service, as far as possible.
- RSK-02, RSK-03: Fleet and Trips need a second instance.
- QR-08: 7 complete trips per second, with reserve.

**Options considered**

| Option | For | Against |
|---|---|---|
| A One database, one schema for all services | joins and transactions over everything | no independence, card tokens readable everywhere |
| B One SQLite file per service | complete separation, nothing to operate | one writer per file, so one instance per service; backups not from one moment |
| C One PostgreSQL server, one database and one login role per service | separation enforced by the server, several writing instances, one backup for all | the server is a common point of failure and a common upgrade |
| D One PostgreSQL server per service | complete separation, also of failures and load | seven servers to operate, back up and upgrade, for a load that one server carries many times over |

**Decision.** Option C. One PostgreSQL 16 server with the databases `accounts`, `fleet`, `pricing`, `payments`, `trips`
and `damage`. Each service connects with its own role, which may connect only to its own database:
`REVOKE CONNECT ... FROM PUBLIC` and `GRANT CONNECT` to the one role. Map has no database (ADR-08).

Access goes through SQLAlchemy 2 Core with the psycopg 3 driver and a small connection pool per process. Core, not the
object mapper, is used on purpose: the conditional statements on which ADR-02 and ADR-05 rest stay visible as
statements. Each service keeps its own history of schema changes with Alembic. A change runs when the service starts,
before it reports readiness (ADR-14).

```mermaid
flowchart LR
  subgraph PG[PostgreSQL 16 server]
    D1[(accounts)]
    D2[(fleet)]
    D3[(pricing)]
    D4[(payments)]
    D5[(trips)]
    D6[(damage)]
  end
  AC[Accounts] -->|role accounts| D1
  FL[Fleet, 1 or 2 instances] -->|role fleet| D2
  PR[Pricing] -->|role pricing| D3
  PA[Payments] -->|role payments| D4
  TR[Trips, 1 or 2 instances] -->|role trips| D5
  DA[Damage] -->|role damage| D6
  FL -. refused: no right to connect .-> D4
```

**Rationale.** Separate files (B) make a forbidden access visible at once: the table does not
exist. Option C keeps that property in another form: the role of Fleet cannot even connect to the database of Payments,
and the attempt is refused by the server. What option C adds is several writers. Two instances of Fleet or Trips can
work on one database, and conditional statements and row locks keep them from contradicting each other.

Option D would also separate failures, which matters for QR-03. But the measured load (SRS section 10) is a small
fraction of what one server handles, and a single well-run server with a replica fails less often than seven
servers run by small teams. If one service ever disturbs the others, it moves to its own server by changing one
connection string.

A physical backup of one PostgreSQL server is consistent at one moment for all databases. The danger of separate
files, that after a restore Trips may know a trip that Payments does not, disappears for backups. It remains for a
restore of a single database.

**Consequences**
- *Positive:* each schema belongs to one team. Another role cannot read it, and an automatic check can prove this.
- *Positive:* Fleet and Trips can run two instances (RSK-02, RSK-03). Recovery work can be shared (ADR-05).
- *Positive:* one backup of the server is consistent for all services.
- *Negative:* the server is a common point of failure. If it stops, every service except Map stops. *Planned:* a
  streaming replica with automatic failover before operation.
- *Negative:* questions over several services ("income per model") still cannot be answered by one query. A reporting
  service would read the events (ADR-07).
- *Negative:* tests that check locks and indexes need a real server (ADR-16, level 2).
- *Reconsider if* one service needs a different database product, its load disturbs the others, or the data has to be
  divided by city (ASM-06).

**Verification.** F03 checks that every service uses only its own tables. *Planned:* a level-2 test that the role of
each service is refused by every other database, and experiment e7 repeated on PostgreSQL.

**Related.** Follows ADR-02. Takes away the common transaction and thereby causes ADR-04 and ADR-07. Tested by ADR-16.

---

## ADR-04 A trip is an orchestrated saga

**Status:** accepted. **Date:** 1 December 2026.

**Context.** Starting a trip needs four services: Accounts, Pricing, Payments and Fleet. Ending and billing need three. A
common transaction does not exist (CON-03, ADR-03). Each step can be refused, and each can have an unknown outcome.

**Decision drivers**
- QR-01: no half trips.
- QR-17: staff see where a trip stands and why.
- FR-13: the customer waits in front of the car and needs an answer within a second.
- FR-16: a start that takes too long is undone.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Distributed transaction (two-phase commit) | looks like one transaction | payment provider and car do not support it; a coordinator that fails leaves locks in all services |
| B Choreography: each service reacts to the event of the previous one | no central part, loose coupling | the process is written nowhere; a time limit for the whole start belongs to nobody; "where is trip 4711?" needs four log files |
| C Orchestration: Trips calls the others and knows the order | the process can be read in one file, answer to the customer is simple, one place for time limits and compensation | Trips depends on four services and is needed for every trip |
| D Orchestration by a workflow engine such as Temporal | the engine stores every step and repeats it; time limits and compensation are built in | one more system with its own database to operate; the saga is small enough to be written directly |

**Decision.** Option C for the trip, from the start to the payment. Option B for everything that is not part of it:
map, damage, debts (ADR-07).

The order of the steps is chosen so that the cheapest come first, and what is hardest to undo comes last:

| # | Step | Kind | Compensation |
|---|---|---|---|
| 1 | may drive? | reads only | none |
| 2 | note tariff | reads only | none |
| 3 | hold 50 EUR | can be undone completely | release |
| 4 | unlock the car | can be undone as long as nobody has driven away | lock again |
| | *from here on, the trip exists* | | |
| 5 | lock the car, check the area | refusal leads back to the trip | none |
| 6 | calculate the price | reads only | none |
| 7 | charge | cannot be undone, only repeated | a declined charge becomes a debt |

```mermaid
sequenceDiagram
  actor C as Customer
  participant T as Trips
  participant A as Accounts
  participant P as Pricing
  participant PA as Payments
  participant F as Fleet
  C->>T: POST /trips (car)
  T->>T: store STARTING
  T->>A: may drive?
  A-->>T: yes
  T->>P: current tariff
  P-->>T: tariff
  T->>PA: hold 50 EUR, key trip:hold
  PA-->>T: held
  T->>F: take (unlock)
  F-->>T: unlocked
  T->>T: store ACTIVE
  T-->>C: trip is active
  Note over T,F: a refusal, or 8 s without success: store CANCELLING, then release and untake
```

**Rationale.** Steps 1 to 4 are short, and a person waits for the result. This is what a call is made for. Steps 5 to 7
can no longer be undone, because the trip has been driven (BR-11). There the saga changes its direction: it no longer
goes back, it only goes on, until it succeeds.

The usual argument against an orchestrator is that it collects business logic. Here it contains the order of the steps
and nothing else: prices, areas, cards and permissions are decided by the services it asks.

A workflow engine (option D) would replace the stored state and the recovery loop of ADR-05 with tested machinery. For
seven steps and one process, it costs more to operate than the 40 lines it replaces.

**Consequences**
- *Positive:* the process of a trip is readable in 40 lines. An unfinished trip shows its state, the number of attempts
  and the reason.
- *Positive:* there is no chain of waiting. The services that Trips asks never ask anybody else (F05).
- *Negative:* without Trips, no trip can be started or ended (RSK-03).
- *Negative:* a start is visible to others while it is incomplete. The car is in use although the trip may still be
  cancelled. This lasts at most 8 seconds.
- *Reconsider if* a second process needs the same steps, for example station-based rental. Then option D should be
  considered.

**Verification.** F04, F05, F06, `test_reasons_against_a_start`, `test_car_that_does_not_answer_costs_nothing`,
`test_start_that_takes_too_long_is_cancelled`.

**Related.** Follows ADR-03. Completed by ADR-05, restricted by ADR-06, complemented by ADR-07, made visible by ADR-15.

---

## ADR-05 Stored state, repeatable steps and cancellation marks

**Status:** accepted. **Date:** 1 December 2026.

**Context.** ADR-04 describes what happens if every step answers. Five things can go wrong at every one of seven calls:
the request is lost, the request arrives much too late, the answer is lost, the caller crashes before the call, the
caller crashes after it. For the caller, the first three look the same: silence.

**Decision drivers**
- QR-01: no violated invariant, whatever fails.
- QR-02: continuation after a restart without any person.
- FR-14: nothing remains of a cancelled start.
- FR-21: exactly one charge.
- RSK-05: after a long outage, waiting bills are worked off quickly.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Keep the state in memory, undo in an exception handler | simple, usual | a crash forgets everything: money stays blocked, cars stay open |
| B Store a log of all steps and answers, replay it after a crash | general, basis of workflow engines | a lot of machinery: a log to write and replay, or a workflow engine to operate |
| C Store only the state, make every step repeatable, start the state again after a crash | small, no log, the same code for the normal case and for recovery | every provider must guarantee repeatability, also for steps that arrive late |

**Decision.** Option C, with four rules:

1. **State first.** The new state is stored before the first call of that state. A crash at any point therefore leaves a
   trip that the recovery loop finds and continues.
2. **Every step is repeatable.** Holds and charges are identified by the trip, so a repetition returns the first result.
   The payment provider receives the same key again (ASM-04).
3. **Compensation leaves a mark.** `untake` and `release` record the cancellation even if there is nothing to undo. A
   request that was lost on the way and arrives later finds the mark and is refused.
4. **States change conditionally.** `UPDATE ... WHERE id=? AND state=?`. Two workers on one trip cannot contradict each
   other: the second one changes nothing.

Several recovery workers, in one or in several instances of Trips, share the unfinished trips. Each worker
takes a batch with `SELECT ... FOR UPDATE SKIP LOCKED`, so no two workers handle the same trip at the same time. Rule 4
remains the guarantee; the lock only avoids wasted work.

**Rationale.** Each rule was tested by taking it away. Experiment e1 places every kind of fault at every call, alone and
in pairs, with immediate and with much too late continuation, and then checks the six invariants:

| Variant | Single faults (70) | Pairs of faults (1,800) | What goes wrong |
|---|:-:|:-:|---|
| **All rules** | **0** | **0** | |
| Without cancellation marks (rule 3) | 0 | 48 | unlocked cars without a trip, money blocked forever |
| Without repeatable steps (rule 2) | 20 | 268 | double charges, money blocked twice |
| Without stored state (rule 1) | 10 | 288 | money blocked forever, unlocked cars without a trip |

The second line is the most instructive. No single fault reveals the missing mark, only a combination of two does. Such a
mistake survives every ordinary test and appears in operation.

**Consequences**
- *Positive:* normal operation and recovery are the same function (`advance`). There is no rarely used second path.
- *Positive:* 45 kills of running processes led to no violation, and the system was at rest after 0.2 s (e2).
- *Positive:* waiting bills are shared by several workers, so the time after a long outage of Payments
  shrinks with the number of workers (RSK-05).
- *Negative:* marks and finished payments stay in the databases. They may be deleted when no delayed request can arrive any
  more. 30 days are generous.
- *Negative:* each worker still handles one trip at a time. On the prototype, one loop needed 5.9 s for 960 waiting bills.
- *Negative:* an unexpected refusal during compensation is repeated forever with growing intervals. This is intended. It
  stays visible in the list of unfinished trips until a person has removed the cause.
- *Reconsider if* steps become long or parallel. Then option B is worth its effort.

**Verification.** F06, `test_no_single_fault_leaves_anything_broken`, `test_no_crash_at_a_write_leaves_anything_broken`,
`test_delayed_hold_after_cancellation_is_refused`, `test_delayed_take_after_cancellation_is_refused`,
`test_cancellation_overtakes_a_hold_in_progress`, experiments e1 and e2. *Planned:* a level-2 test with two Trips
instances and 960 waiting bills.

**Related.** Completes ADR-04, needs ADR-10 (three outcomes), ADR-11 (keys) and ADR-03 (row locks).

---

## ADR-06 Ending a trip waits only for the lock

**Status:** accepted. **Date:** 1 December 2026.

**Context.** At the end of a trip, the price has to be calculated and the card charged. If the customer waits for both, an
outage of Pricing or Payments keeps people in a trip that they want to end, while the minutes are counted.

**Decision drivers**
- G2: nobody is trapped in a trip.
- BR-09: delays of the system are not paid by customers.
- FR-22, BR-05: the operator bears the risk that the late charge is declined.

**Options considered**

| Option | For | Against |
|---|---|---|
| A The customer waits for lock, price and charge | the bill is shown at once, declined cards are noticed at once | the trip cannot be ended while Pricing or Payments is down |
| B The customer waits for the lock, the rest follows | ending needs only Trips and Fleet | the bill appears a moment later; a declined card is noticed when the customer has gone |
| C The customer waits for nothing | ending always works at once | nobody knows whether the car is locked; the customer walks away from an open car |

**Decision.** Option B. The time is recorded with the request. `end` carries the saga on until the state BILLING and then
answers. The recovery loop does the rest.

```mermaid
sequenceDiagram
  actor C as Customer
  participant T as Trips
  participant F as Fleet
  participant P as Pricing
  participant PA as Payments
  C->>T: POST /trips/{id}/end
  T->>T: store LOCKING with the time of the request
  T->>F: give back (check area, lock)
  F-->>T: locked
  T->>T: store BILLING
  T-->>C: trip has ended
  Note over T,PA: later, in a recovery worker, repeated until it succeeds
  T->>P: price for the recorded time
  P-->>T: price
  T->>PA: capture, key trip:charge
  PA-->>T: captured or declined
  T->>T: store COMPLETED or UNPAID
```

**Rationale.** The lock is the only step that the customer can influence: park elsewhere, close the door, try again. The
price and the charge do not need the customer. The risk of a declined card exists in option A as well, because the trip
has already been driven, and the hold of 50 EUR (BR-05) limits it.

The reverse case was examined too. If the lock does not answer, the trip stays in LOCKING. The time is already fixed, so
the customer does not pay for the wait.

Ending a trip needs only Trips, Fleet and the database server.
It needs neither Redis nor any service of monitoring: events about the end wait in the outbox if Redis is down (ADR-07).

**Consequences**
- *Positive:* with Accounts, Pricing, Payments, Damage and Map stopped one after the other, ending works in every case (e3).
- *Positive:* the answer takes 5.7 ms instead of the sum of three services, and stays at 5.2 ms while Payments hangs (e6).
- *Negative:* a trip without a bill exists for a moment, usually below 0.3 s. The app has to show this state.
- *Negative:* a customer can start another trip while a bill is still open (RSK-07).
- *Reconsider if* losses from declined late charges exceed the cost of a higher hold.

**Verification.** F07, `test_ending_needs_only_fleet`,
`test_time_stops_when_the_customer_ends_not_when_the_bill_is_made`, experiments e3 and e6. *Planned:* e3 repeated with
Redis stopped.

**Related.** Restricts ADR-04, possible because of ADR-05.

---

## ADR-07 Events through an outbox, relayed to Redis Streams

**Status:** accepted. **Date:** 8 December 2026.

**Context.** Four reactions do not belong to the trip itself: the map follows Fleet, Fleet follows Damage, Damage follows
Trips, Accounts follows Payments. They may be late, but they must not be lost and must not take effect twice. A debt that
is counted twice would close an account forever.

The simplest form, an outbox table that readers ask every 0.2 s for new rows over an internal address, was measured on
the prototype. It works, but the delay is bound to the interval (185 ms, e5), five readers ask about 25 times per
second also at night, and events are never deleted (RSK-06).

**Decision drivers**
- FR-07, FR-22: no event lost, none effective twice.
- QR-06: at most one second late; less is better for the map.
- QR-21: a restart of the broker, a relay or a reader loses nothing and repeats nothing.
- QR-03: the publisher does not depend on the readers, and a stopped broker stops no trip.
- A reader without memory, such as the read model of the map, can start again from the beginning.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Outbox, readers pull it over an internal address | nothing extra to run, a reader can start from any position | delay of the interval, constant small requests, no deletion |
| B Outbox, relayed to RabbitMQ | delivery within milliseconds, routing, dead-letter queues, widely used | an acknowledged message is gone: the map and any new reader cannot start from the beginning without another source |
| C Outbox, relayed to Redis Streams | delivery within milliseconds, consumer groups, a reader can start from any entry, Redis is needed anyway for the map and the gateway (ADR-08, ADR-09) | lives in memory, so the length has to be limited; weaker durability than a log on disk (ASM-07) |
| D Outbox read by Debezium into Kafka | a durable log, very high throughput, no relay code | three more systems (Kafka, Connect, Debezium) for a few events per second |

**Decision.** Option C. The outbox is the source of every event, and Redis Streams carry the events from it to the
readers.

```mermaid
flowchart LR
  subgraph PAY[Payments]
    H[request handler] -->|1 one transaction: change and outbox row| DB[(payments database)]
    DB -.->|2 NOTIFY at commit| R[relay]
    R -->|3 read unsent rows in order| DB
  end
  R -->|4 XADD| S[[stream payments.events]]
  S -->|5 XREADGROUP, group accounts| CO
  subgraph ACC[Accounts]
    CO[consumer] -->|6 one transaction: effect and position| DB2[(accounts database)]
  end
  CO -->|7 XACK| S
```

1. **Publishing.** A service writes the event into its outbox in the same transaction as the change.
2. **Relay.** One relay per service, running inside one of its instances (a PostgreSQL advisory lock chooses which).
   It is woken by `NOTIFY` at commit and also looks every second. It adds unsent rows in order to the stream of its
   service with `XADD`, then marks them as sent. A crash between adding and marking adds the entry once more.
3. **Reading.** Each reading service has one consumer group per stream it reads. One consumer of a group is active at a
   time, so events of one publisher are handled in order. It waits with `XREADGROUP ... BLOCK`, so there is no polling.
4. **Exactly one effect.** The consumer stores the effect and the number of the event in one transaction and skips
   every event with a number it has already reached. Only then does it acknowledge with `XACK`. Entries of a consumer
   that crashed are taken over after 30 s with `XAUTOCLAIM`.
5. **Retention.** Streams keep 7 days (`XADD ... MINID`). Outbox rows are deleted after 30 days. A reader that needs more
   is fed again from the outbox by the relay.
6. **Envelope.** Every entry carries the source, the number, the type, the time, the trace context (ADR-15) and the data.

**Rationale.** The outbox solves the crash between commit and sending, and every option needs it. The choice is only
about the transport.

RabbitMQ (B) is the usual broker for this, and its routing is better than that of Redis. But it deletes a message once
it is acknowledged, while two readers here depend on starting again from the beginning: the read model of the map, and
any new reader such as reporting. Kafka (D) keeps the log on disk and is the right tool at a much larger scale, but it
brings three systems for a few events per second (SRS section 10). Redis Streams keep history like pulled feeds,
deliver at once instead of after an interval, and Redis is already needed for the map and the gateway, so the choice
adds no system.

The rule that makes an event effective exactly once is simple: effect and position are stored
together. Duplicates can now arise in two places, at the relay and at the consumer, and the same rule absorbs both.

**Consequences**
- *Positive:* delay is no longer bound to an interval. It is expected in the order of milliseconds and has to be measured
  (e5 repeated).
- *Positive:* no requests at night. A new reader is a new consumer group and changes nothing in existing services.
- *Positive:* if Redis is down, events wait in the outboxes. Nothing is lost, and trips are started and ended (ADR-06).
- *Negative:* Redis is shared by all streams, the map and the gateway (RSK-10).
- *Negative:* the order is only guaranteed within one publisher. No reader here needs more.
- *Negative:* one active consumer per group limits a reader to what one process can handle. At the expected load this
  is far away.
- *Reconsider if* there are more than about 1,000 events per second, or readers need months of history, for example for
  analysis. Then the same outbox is read by Debezium into Kafka (option D).

**Verification.** F04, `test_event_and_change_belong_together`, `test_an_event_takes_effect_once`,
`test_effect_and_position_belong_together`, `test_long_feeds_are_read_in_parts`. *Planned:* the scenario of QR-21 as a
level-2 test (relay killed between adding and marking, reader killed between storing and acknowledging, Redis
restarted), and experiment e5 repeated.

**Related.** Follows ADR-03, complements ADR-04, basis of ADR-08, uses the trace context of ADR-15.

---

## ADR-08 The map is a read model in Redis

**Status:** accepted. **Date:** 8 December 2026.

**Context.** The map is by far the most frequent request, estimated at 30 views per trip (ASM-03). The truth about cars
lies in Fleet, which also decides reservations and unlocks cars. A map that each instance keeps in its own memory has
to read the whole feed of Fleet when it starts. On the prototype this took 5.3 s for 100,000 events, it grows with time
(RSK-06), and two instances may show slightly different maps.

**Decision drivers**
- QR-10: people who look do not slow down people who reserve.
- QR-03: the map survives an outage of Fleet, and Fleet survives an outage of the map.
- QR-07: capacity can be added without touching Fleet.
- QR-06: at most one second old.
- QR-16: a read model that starts empty is complete within 30 s.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Fleet answers the map from its own database | always up to date, no further service | looking competes with reserving for the same process |
| B Each Map instance keeps free cars in memory, filled by events | nothing to back up, no other system | replay at every start, own spatial code, instances can differ |
| C A projector keeps free cars in a geospatial index in Redis, Map instances only read it | instances start at once and agree, spatial search built in | Redis becomes necessary for the map |
| D Own database with a spatial extension (PostGIS) | rich spatial queries, on disk | a second database for data that can be rebuilt at any time |

**Decision.** Option C. A projector, the only writer, reads `fleet.events` as the consumer group `map` (ADR-07). For each
CarChanged it either adds the car to the geospatial set `map:free` with `GEOADD` and stores its charge and model, or
removes it, together with its position in the stream, in one Redis transaction (`MULTI`/`EXEC`). Cars below 15 % charge
are never added (BR-04). Map instances are stateless. They answer with
`GEOSEARCH map:free FROMLONLAT lon lat BYRADIUS 2 km ASC COUNT 30`.

```mermaid
flowchart LR
  FL[Fleet] -->|outbox, relay| S[[fleet.events]]
  S -->|group map| PJ[map projector]
  PJ -->|GEOADD or ZREM, with position, in MULTI| G[(Redis: map:free)]
  GW[Gateway] --> M1[Map instance 1] & M2[Map instance 2]
  M1 & M2 -->|GEOSEARCH| G
```

**Rationale.** The expected reason for a separate map was speed. The measurement (e5) did not confirm it:
one instance answered 1,216 views per second, and Fleet with an index answered 1,082. The reason that did survive the
measurement is independence:

| While the map is viewed at full load | Reservation, median | Reservation, 95 % below |
|---|:-:|:-:|
| nobody looks at the map | 2.0 ms | 2.5 ms |
| **map as its own service** | **2.4 ms** | **2.8 ms** |
| map answered by Fleet | 6.0 ms | 8.9 ms |

Option C keeps this independence, because reading the map never touches the database of Fleet. It removes what was
measured as the weakness of option B: an instance no longer replays anything when it starts, all instances show the
same map, and no own grid code is needed, because Redis provides the search. Option D would offer more, but the
map needs one query, and a second database for rebuildable data is not worth it.

Staleness does not harm correctness. Whoever selects a car that has just been taken receives a refusal from Fleet, which
alone decides (FR-09).

**Consequences**
- *Positive:* looking at the map hardly affects reserving. The map works while Fleet is down, with its last state.
- *Positive:* a new Map instance answers within a second of starting. Capacity is added by starting more instances.
- *Negative:* if Redis is down, the map is down. Reserving and ending trips still work, because they do not need the map.
- *Negative:* if Redis loses its data, the projector replays the stream of Fleet from its beginning (QR-16). Beyond 7 days
  of stream, the relay of Fleet feeds it again from the outbox. *Planned:* a periodic snapshot event with the state of
  every car, so that 7 days always suffice.
- *Negative:* one more network step per view, below a millisecond.
- *Reconsider if* the map needs filters that a geospatial set cannot answer, such as polygons or routes. Then option D.

**Verification.** F08, `test_map_keeps_its_last_state_while_fleet_is_down`,
`test_map_is_complete_again_after_a_restart`, experiment e5. *Planned:* F08 changed to "Map writes nothing but the read
model", and e5 repeated with Redis.

**Related.** Follows ADR-07.

---

## ADR-09 One gateway, tokens signed by Accounts, an internal network

**Status:** accepted. **Date:** 8 December 2026.

**Context.** Seven services offer addresses for customers, for staff and for each other. `take` unlocks a car without
asking for money and must never be reachable from outside. Each request needs an identity, and no service except Accounts
knows passwords. If the gateway verified tokens with the same secret that Accounts uses to sign them, whoever stole it
from the gateway could create tokens. A token that is valid for hours and cannot be withdrawn is a risk of its own
(RSK-09).

**Decision drivers**
- QR-12: internal addresses do not exist outside.
- QR-20, FR-43: a token can be withdrawn.
- QR-03: an outage of Accounts must not lock out customers who are signed in.
- FR-34: misuse is stopped before it reaches a service, also with several gateway instances.
- QR-04: no additional call to a service per request.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Each service is reachable and checks the identity itself | no central part | seven doors instead of one; each service needs the means to verify tokens and a rate limit |
| B Gateway asks Accounts for each request | tokens can be withdrawn at once | Accounts becomes necessary for everything |
| C Gateway verifies tokens with a shared secret | one door, no call, works without Accounts | the verifier can also sign; a token cannot be withdrawn |
| D Gateway verifies tokens signed by Accounts with a private key, short validity, a list of withdrawn tokens in Redis | one door, no call to Accounts, the gateway cannot sign, tokens can be withdrawn | one lookup in Redis per request; keys have to be rotated |

**Decision.** Option D.

- **Tokens.** Accounts signs JSON Web Tokens with an Ed25519 private key that only it holds. An access token is valid for
  15 minutes. A refresh token, stored as a hash in Accounts, issues the next one. The gateway fetches the public keys
  from `/internal/keys` and keeps them; a new key is announced before it is used.
- **Withdrawal.** Signing out on all devices stores a time per customer in Redis. A token issued before that time is
  refused. The entry expires with the last token it can affect.
- **Network.** Docker Compose puts the gateway into two networks: `edge`, the only one with a published port, and
  `internal`. All services are only in `internal` and publish no port (ADR-14).
- **Door.** The gateway has a list of permitted beginnings of addresses and answers everything else
  with 404, also `/internal`. Identity headers from outside are dropped. Services accept identity headers only together
  with the key of the gateway.
- **Rate limit** per address in Redis, so that all gateway instances count together (FR-34).
- **If Redis is down:** tokens of customers are accepted on their signature alone, for at most their 15 minutes.
  Tokens of staff are refused. Rate limits fall back to a count in each gateway process.

```mermaid
sequenceDiagram
  actor C as Customer
  participant G as Gateway
  participant R as Redis
  participant S as Service (internal network)
  C->>G: request with access token
  G->>G: verify the signature with the public key of Accounts
  G->>R: withdrawn? within the rate limit?
  R-->>G: no, yes
  G->>S: request, identity headers, key of the gateway
  S-->>G: answer
  G-->>C: answer
```

**Rationale.** A list of what is permitted fails safely: a forgotten entry is an address that does not work. The
internal network adds a layer below it: even a mistake in that list cannot open a port that does not exist outside.

Asymmetric signatures separate the right to sign from the right to verify. A copy of what the gateway holds is no
longer enough to create a token. The short validity and the list of withdrawn tokens close RSK-09 for the price of one
lookup in Redis, which is below a millisecond.

The rule for an outage of Redis follows the order of importance in SRS section 9: being able to end a trip (QR-03) is
worth more than withdrawing a customer token a few minutes earlier. Staff functions are not needed to end a trip, so
for them security wins.

**Consequences**
- *Positive:* with Accounts stopped, signed-in customers see the map, reserve and end trips (e3), for as long as their
  refresh is not needed.
- *Positive:* a stolen token is useful for at most 15 minutes, or until it is withdrawn.
- *Positive:* one place for rate limits, also with several gateways.
- *Negative:* a customer has to renew the token every 15 minutes, which needs Accounts. If Accounts is down longer than
  that, customers have to wait to sign in again; ending a running trip is still possible with a token that was valid at
  the start of the outage, as the gateway accepts it until it expires.
- *Negative:* all services still share one key with the gateway (RSK-08). *Planned:* certificates per service, so that
  only Trips may call Payments.
- *Negative:* the gateway is needed for everything. It keeps no state of its own, so a second instance is possible at any
  time.
- *Negative:* traffic inside the internal network is not encrypted.
- *Reconsider if* other companies use the interface. Then they need their own keys, limits and versions.

**Verification.** F09, F10, `test_internal_addresses_do_not_exist_outside`,
`test_identity_comes_only_from_a_valid_token`, `test_nothing_works_without_the_key_of_the_gateway`,
`test_customers_cannot_use_internal_addresses`. *Planned:* a token signed with a foreign key is refused, a withdrawn
token is refused within one minute (QR-20), and no service container publishes a port.

**Related.** Follows ADR-01, uses the networks of ADR-14.

---

## ADR-10 Three outcomes, time limit and circuit breaker on httpx

**Status:** accepted. **Date:** 8 December 2026.

**Context.** A call inside one process either returns or raises. A call over a network has a third outcome: silence. A
slow service is more dangerous than a dead one, because it holds threads and loops of others. And each new connection
costs time. A client library handles connections, but it does not know which outcome is definite for the business.

**Decision drivers**
- QR-09: a hanging service must not delay uninvolved trips.
- FR-17: the saga must know whether a step certainly did not happen.
- FR-36: requests that change something are never sent twice by accident.
- QR-04: response time.

**Options considered**

| Option | For | Against |
|---|---|---|
| A httpx with a time limit, every error is an exception | simple, connection pool built in | a refusal and silence look the same, so the saga cannot decide between undoing and repeating; a hanging service costs the time limit again and again |
| B httpx, plus the three outcomes and a circuit breaker in the common kit | the library handles connections, the kit keeps the meaning for the business | a breaker with state in each process |
| C General libraries for repetition and breaking (tenacity, pybreaker) used directly in the services | ready-made, widely used | they repeat any failed call, also a change (against FR-36), and count refusals as failures |
| D A separate network process next to each service (service mesh) | no code in the services, uniform for all languages | doubles the number of processes; cannot know which outcome is definite for the business |

**Decision.** Option B, in the module `rpc` of the common kit:

- **Client.** One `httpx.AsyncClient` per target with a pool of kept connections. The pool discards a connection that
  the other side has closed before it reuses it.
- **Outcomes.** An *answer* (2xx, done), *Refused* (4xx, certainly not done, with a reason), *Unavailable* (no answer,
  5xx or broken connection: unknown). Only Refused permits the saga to undo at once. Unavailable means: repeat.
- **Time limit** of 2 seconds for each call, 0.5 seconds of it for connecting.
- **Repetition** by the kit only for reading requests. A change is never repeated by the kit (FR-36); the saga repeats
  it with its own key (ADR-05).
- **Circuit breaker** per target: after three failures in a row, calls fail at once for 2 seconds, then one probing call
  is let through. Refusals do not count.
- **Several instances** are asked in turn. The next one is tried only if connecting failed, that is, if nothing was sent.

```mermaid
stateDiagram-v2
  [*] --> CLOSED
  CLOSED --> CLOSED: answer or refusal
  CLOSED --> OPEN: third failure in a row
  OPEN --> HALF_OPEN: 2 s passed
  HALF_OPEN --> CLOSED: probing call answered
  HALF_OPEN --> OPEN: probing call failed
```

**Rationale.** Each part was measured with and without on the prototype.

| Part | Without | With | Experiment |
|---|---|---|---|
| Circuit breaker: uninvolved trip while Payments hangs | 35.5 s | 1.3 s | e6 |
| Circuit breaker: failed start while Payments hangs, median | 2,040 ms | 5 ms | e6 |
| Kept connections: start of a trip, median | 51.6 ms | 9.5 ms | e4 |

Two faults of earlier versions led to this form. The gateway first repeated every request on a dead connection, and a
damage report could be recorded twice. It then opened a new connection for every change, which on the development
computer cost up to 25 ms each.

General libraries (C) know HTTP, but not which outcome is definite for the business. A retry decorator around a hold
would repeat it without knowing whether the first one arrived, which is exactly the mistake FR-36 forbids. The breaker
itself is about 40 lines and stays in the kit. httpx is used for what it does well: connections, pools and time limits.

**Consequences**
- *Positive:* a hanging service costs its callers almost nothing.
- *Positive:* connection handling comes from a library and is not written by hand.
- *Negative:* calls are asynchronous, so the saga and every handler that calls become asynchronous too. A blocking call
  inside them would stop the whole process (ADR-13).
- *Negative:* after a recovery, a service is avoided for up to 2 seconds. One probing call per phase still waits for the
  time limit.
- *Negative:* the breaker lives in the memory of each process. Two gateways learn about an outage separately. Its state
  is visible as a metric (ADR-15).
- *Reconsider if* services are written in several languages. Then option D saves repeated implementation.

**Verification.** F11, `test_three_outcomes_of_a_call`, `test_breaker_opens_and_closes_again`,
`test_refusals_do_not_open_the_breaker`, `test_dead_connection_is_noticed_before_sending`,
`test_connection_that_dies_while_in_use_is_repeated_only_for_reading`, experiments e4 and e6. *Planned:* the same tests
against the httpx version of `rpc`, and F11 changed to check the time limit of every client.

**Related.** Follows ADR-01 and ADR-13, needed by ADR-05.

---

## ADR-11 Card data and money only in Payments

**Status:** accepted. **Date:** 1 December 2026.

**Context.** Whatever comes into contact with card data has to be checked and protected with special effort. Charging
twice is the most visible mistake the system can make.

**Decision drivers**
- CON-01, QR-11: no card numbers, tokens in one service only.
- FR-21: exactly one charge.
- BR-05, BR-11: money is blocked before the trip, and a declined charge becomes a debt.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Trips talks to the payment provider | one service less, one call less | tokens next to movement data; a change of provider touches the trip |
| B Payments as a thin wrapper without own records | no second truth | after a lost answer, nobody knows what the provider has done |
| C Payments with own records for each trip, keyed operations, own debts | one place for cards, repetition is harmless, debts are recorded where they arise | two records (own and provider) that have to be compared |

**Decision.** Option C. Trips knows a trip and an amount, but neither a card nor a provider. Payments calls the provider
with the key `trip:operation`, stores the result, and publishes an event in the same transaction. The card belongs to the
key of a debt payment: another card is another attempt, the same card is a repetition.

**Rationale.** The order inside Payments is: ask the provider first, then store. A crash in between loses only the own
record. The repetition asks the provider with the same key, receives the first answer and completes the record. The
reverse order would store a charge that may never have happened.

The release of a hold works the other way round: the mark is stored first, then the provider is asked. This way, a hold
that arrives at the same moment sees the mark and gives the money back itself.

This second rule was incomplete at first, and a planted fault revealed it. The release had already used its key at the
provider when nothing was blocked yet, so the second release counted as a repetition and did nothing. A release without a
hold must therefore not be recorded by the provider. This has to be checked with the real provider (SRS, open point 1).

The database of Payments is reachable only with the role of Payments (ADR-03), and card tokens must not
appear in traces or log lines (ADR-15).

**Consequences**
- *Positive:* no other service contains a token, and an automatic check proves it. The provider can be exchanged in one file.
- *Positive:* a crash between provider and own record leads to one charge.
- *Negative:* own record and provider can differ if ASM-04 is wrong. *Planned:* daily comparison (RSK-04).
- *Negative:* the price is transmitted by Trips. A faulty Trips could demand a wrong amount. Payments only limits it.
- *Reconsider if* a second payment method works without a hold, for example direct debit.

**Verification.** F12, `test_charged_once_although_answers_get_lost`, `test_crash_between_bank_and_own_records`,
`test_cancellation_overtakes_a_hold_in_progress`, `test_paying_a_debt_opens_the_account`.

**Related.** Follows ADR-02, needed by ADR-05.

---

## ADR-12 A versioned common kit and names from the container network

**Status:** accepted. **Date:** 8 December 2026.

**Context.** Seven services need the same technical parts: HTTP, database access, calls, events, tokens and
telemetry. Common code couples services, and copied code repeats mistakes. The services also have to find each other.
A kit that is a folder inside the project changes for all services at once, and a fixed table of addresses has to be
kept by hand.

**Decision drivers**
- QR-14: a change of one service must not force others to be released.
- QR-15: all services can run in one process for tests.
- The saga depends on every service treating outcomes alike (ADR-10).

**Options considered**

| Option | For | Against |
|---|---|---|
| A Each service brings its own technical code | complete independence, any language | six mistakes instead of one; the saga depends on all of them treating outcomes alike |
| B Common kit without business knowledge, as a versioned package | one implementation of the difficult parts, tests can replace the network in one place, each service chooses when to update | an incompatible change has to be carried through all services over time |
| C Common kit including business objects (Car, Trip, ...) | less conversion | a distributed monolith: every new attribute is a release of all services |

For finding each other, three ways were compared: a static table passed by a launcher, the names that the container network
resolves (`http://fleet:8000`), and a registry service such as Consul. A registry would be one more part that must never
fail, for a set of services that changes a few times a year.

**Decision.** Option B, with names from the container network. The kit becomes the package `kerb-kit` with a version
number. Each service names the version it uses. The package has six modules and contains no word of the business:

| Module | Content |
|---|---|
| `web` | creation of a FastAPI application with the error format, identity from headers, health addresses |
| `db` | SQLAlchemy engine, transactions, Alembic on start |
| `rpc` | httpx clients, three outcomes, circuit breaker (ADR-10) |
| `events` | outbox, relay, consumer with positions (ADR-07) |
| `token` | verification of signed tokens with public keys (ADR-09) |
| `telemetry` | OpenTelemetry setup and the propagation of the trace (ADR-15) |

**Rationale.** The difference between B and C is decisive, and it can be checked automatically: the words car, trip,
tariff, price, payment, fleet and damage do not occur in the kit. A version number turns "every change is a release of
all services" into "every service updates when it is ready", which is what QR-14 asks for. Names from the container
network cost nothing, and they become the names of the platform unchanged if the system moves to Kubernetes.

**Consequences**
- *Positive:* a test can place a fault at any call, because all calls pass one function.
- *Positive:* services can update the kit one at a time.
- *Negative:* a security fix in the kit still has to be released in every service, and versions of the kit can differ
  for a while. *Planned:* the version of the kit of each service as a metric.
- *Negative:* a name does not say whether an instance is alive. The caller finds out by trying (ADR-10), and Docker
  restarts instances that fail their health check (ADR-14).
- *Negative:* all services are bound to Python as long as they use the kit. The interface, JSON over HTTP, is not.
- *Reconsider if* instances come and go automatically on several hosts. Then the names of the platform are used.

**Verification.** F13, F01.

**Related.** Follows ADR-01 and ADR-13, supports ADR-10, tested by ADR-16.

---

## ADR-13 Python and FastAPI for every service

**Status:** accepted. **Date:** 8 December 2026.

**Context.** Every service needs a server, routing, validation of input and a description of its interface. With the
standard library alone, all of this is written by hand, for example the check that an amount of 1.5 is refused
(FR-24). The prototype of the system was built this way, with about 1,250 lines and 104 tests, and the chosen language
should keep both.

**Decision drivers**
- QR-14: a team can rewrite one service quickly and safely.
- QR-15: all services still run in one process for tests.
- QR-04: response time, with most of the time spent waiting for other services.
- CON-05: open source.
- Existing code and tests of the prototype should move, not be rewritten.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Python with the standard library only | nothing to install, every line is visible | own server, routing and validation to maintain; no interface description |
| B Python with FastAPI, Pydantic and Uvicorn | validation and OpenAPI from type annotations, asynchronous waiting, ASGI applications run in one process for tests, the existing code moves service by service | dependencies to keep up to date; asynchronous code has its own pitfalls |
| C Java or Kotlin with Spring Boot | ready-made parts for most records here (circuit breaker, gateway, outbox libraries), strong typing, very common in industry | a complete rewrite of code and tests; much more configuration |
| D Go | small, fast services, one file to deploy, simple concurrency | a complete rewrite; few ready-made parts, so outbox and saga are written again |

**Decision.** Option B. Python 3.12 or newer, FastAPI for every service and for the gateway, Pydantic models for every
request and answer, Uvicorn as the server. Dependencies are pinned in a lock file and checked for known weaknesses before
each release.

**Rationale.** The architecture of this system lies in its boundaries, its saga and its rules for failures, and none of
them depends on the language. Option B keeps the code and the tests and replaces exactly the parts that the prototype had to
write itself. Pydantic turns hand-written checks of input into declarations, and FastAPI produces the OpenAPI
description from the same declarations (SRS section 8.1), so the description cannot differ from the code.

Most of the time of a request is spent waiting for another service or the database. Asynchronous handlers wait without
holding a thread, which matters when a service hangs (ADR-10). And an ASGI application can be called in the same process
through `httpx.ASGITransport`, which keeps the fast test level (ADR-16).

Option C would bring more ready-made parts, and option D more speed. Both mean rewriting everything, for a load of 7
trips per second at which neither speed nor ready-made parts decide anything. Because services only talk JSON over HTTP,
a single service can still be written in another language later (ADR-01).

**Consequences**
- *Positive:* validation and interface descriptions come from one source.
- *Positive:* the move can go one service at a time, with all tests passing after each step.
- *Negative:* about twenty dependencies have to be kept up to date. Each one is a possible way in for an attacker.
- *Negative:* a blocking call inside an asynchronous handler stops every request of that process. Rule: database access
  and calls go only through the kit, which is asynchronous.
- *Negative:* Python remains slower than Java or Go per request. At the required load this is irrelevant.
- *Reconsider if* one service needs much more computing power, for example routing. That service can then be written in
  another language.

**Verification.** *Planned:* an architecture check that every service is an application created by `web` of the kit,
and that no handler calls a blocking function of the standard library.

**Related.** Leads to ADR-12 and ADR-10, tested by ADR-16.

---

## ADR-14 Containers, started with Docker Compose

**Status:** accepted. **Date:** 8 December 2026.

**Context.** The system consists of nine processes, PostgreSQL, Redis and
four parts for monitoring. Every developer needs the same setup, the operator needs restarts without a person, and the
internal addresses must not be reachable from outside (ADR-09).

**Decision drivers**
- QR-19: the whole system starts with one command.
- CON-05: containers, open source, all on one computer for development.
- RSK-02, RSK-03: a failed service is restarted within seconds.
- QR-12: services are not reachable from outside.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Processes started by a launcher script | nothing to install | PostgreSQL and Redis installed by hand; no restart; every port reachable on the computer |
| B One image per service, started together with Docker Compose | one command, networks and health checks, the same images for development and operation | one computer only; no scheduling across machines |
| C Kubernetes, also locally with kind or k3d | scheduling, self-healing and scaling across machines, standard in operation | much more to learn and run, for one host |
| D Platform as a service | no servers to operate | depends on one provider; PostgreSQL and Redis bought separately |

**Decision.** Option B.

- **Images.** One Dockerfile with two stages builds every service from the same base (`python:3.12-slim`), running as a
  user without special rights.
- **Compose file.** The services, `gateway`, `postgres`, `redis`, `otel-collector`, `jaeger`, `prometheus` and
  `grafana`. Map runs with two replicas.
- **Networks.** `edge` holds only the gateway and publishes port 8080. `internal` holds the services, PostgreSQL and
  Redis, without published ports. Monitoring user interfaces are published only on `localhost`.
- **Health.** Every service offers `/health/live` and `/health/ready` (SRS section 8.6). A service starts only after the
  database and Redis are healthy, and is restarted if it stops answering.
- **Secrets** come from files that are not in the repository.

```mermaid
flowchart TB
  NET([Internet]) -->|8080| GW
  subgraph Host[One host, docker compose up]
    subgraph EDGE[network edge]
      GW[gateway]
    end
    subgraph INT[network internal, no published ports]
      AC[accounts]
      FL[fleet]
      PR[pricing]
      PA[payments]
      TR[trips]
      DA[damage]
      MA[map x2]
      PG[(postgres)]
      RD[(redis)]
      OC[otel-collector]
    end
    subgraph MON[monitoring, published on localhost only]
      JG[jaeger]
      PM[prometheus]
      GF[grafana]
    end
  end
  GW --> AC & FL & PR & PA & TR & DA & MA
  OC --> JG & PM
  PM --> GF
```

*The gateway is the only container in both networks.*

**Rationale.** Kubernetes (C) would bring what Compose lacks, mainly several machines. The system runs on one host
(SRS section 10 shows that one host carries the load), and a course project gains nothing from operating a cluster. The
images do not depend on Compose: the same images run under Kubernetes later, so the step from B to C changes only the
description of the deployment, not the services.

**Consequences**
- *Positive:* one command starts everything, and every developer has the same versions of PostgreSQL and Redis.
- *Positive:* failed services are restarted by Docker. Services cannot be reached from outside the host.
- *Positive:* the images that were tested are the images that run.
- *Negative:* Docker is required to run the whole system (RSK-11). The in-process test level does not need it (ADR-16).
- *Negative:* one host is still one point of failure. If it stops, everything stops.
- *Negative:* Compose spreads requests over the two Map replicas by name, without knowing whether one is healthy. The
  kit tries the next one (ADR-10).
- *Reconsider if* the system needs more than one host or automatic scaling. Then option C.

**Verification.** *Planned:* the build runs `docker compose up`, waits for readiness, runs `demo.py` against the
gateway, and checks that no container except the gateway publishes a port.

**Related.** Follows ADR-01, provides the networks for ADR-09 and the collector for ADR-15.

---

## ADR-15 Observability with OpenTelemetry, Prometheus and Grafana

**Status:** accepted. **Date:** 8 December 2026.

**Context.** A trip passes through up to five services, Redis and the database. When it is slow or stuck, the list of
unfinished trips (FR-31) shows where the saga stands, but not why: which call waited, which breaker was open, which
reader was behind. The relays and consumers of ADR-07 add places where something can wait unseen.

**Decision drivers**
- QR-18, FR-44: the path of a trip through all services can be followed.
- QR-17: what is stuck is seen without reading log files.
- QR-13, CON-02: no personal data in traces, metrics or log lines.
- CON-05: open source.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Structured log lines only | simple, one tool | the path of one request through seven services has to be puzzled together; no numbers over time |
| B OpenTelemetry for traces, metrics and log lines, with a collector, Jaeger, Prometheus and Grafana | one standard for all three kinds of data; automatic instrumentation for FastAPI, httpx, SQLAlchemy and Redis; every part open source | four more containers; data about requests has to be kept free of personal data |
| C A commercial monitoring service | little to operate, good user interface | licence costs (against CON-05); data leaves the system |

**Decision.** Option B.

- **Traces.** Every service is instrumented automatically for incoming requests, calls, database statements and Redis
  commands. The context travels in the `traceparent` header and, for events, in the envelope (ADR-07), so the reaction
  to an event appears in the same trace as its cause. The number of the trip is an attribute of every span of a trip.
- **Metrics.** For every service: requests, errors and duration. In addition: state of each circuit breaker, age of the
  oldest unsent outbox row, entries waiting in each consumer group, number of unfinished trips.
- **Log lines** as JSON with the number of the trace.
- **Alerts** in Grafana: an outbox row older than 10 s, a trip unfinished for more than 60 s, a breaker open for more
  than 30 s.
- **Privacy.** Spans, metrics and log lines carry identifiers only. Bodies of requests are not recorded.

```mermaid
flowchart LR
  S[Gateway, services, relays, consumers] -->|OTLP| OC[OpenTelemetry Collector]
  OC -->|traces| JG[Jaeger]
  OC -->|metrics| PM[Prometheus]
  PM --> GF[Grafana: dashboards and alerts]
  JG --> GF
```

**Rationale.** The list of unfinished trips answers "which trips are stuck". Traces answer "where and why", which is
what operations need next (UC-08). The two new places where events can wait, the relay and the consumer group, become
numbers that can raise an alert before a customer notices that the map is old.

OpenTelemetry is a standard, not a product. The services send to the collector, and the collector decides where data
goes, so Jaeger or Prometheus can be exchanged without touching a service.

**Consequences**
- *Positive:* a stuck trip can be followed across services by its number (QR-18).
- *Positive:* a reader that falls behind or a breaker that stays open is seen at once.
- *Negative:* four more containers. In operation, traces are sampled: all slow and failed requests are kept, a small
  share of the rest.
- *Negative:* instrumentation costs a few percent of response time.
- *Negative:* every new attribute is a possible leak of personal data. *Planned:* a check that rejects attributes named
  like a name, an e-mail address or a card.
- *Reconsider if* the amount of data exceeds what one collector handles.

**Verification.** *Planned:* a level-2 test that starts a trip and finds one trace with spans of Trips, Accounts,
Pricing, Payments and Fleet; and a check that no span of the test contains the e-mail address of the test customer.

**Related.** Makes ADR-04 visible, measures ADR-07 and ADR-10, runs in the containers of ADR-14.

---

## ADR-16 Tests on two levels

**Status:** accepted. **Date:** 8 December 2026.

**Context.** The 104 tests run in one process in about 15 to 25 s. The network is simulated in one function, so a
fault can be placed at every call. PostgreSQL and Redis add behaviour that this level cannot show. Their locks, isolation and streams cannot be
reproduced faithfully by SQLite or by a replacement in memory, and these are exactly the properties on which ADR-02,
ADR-05 and ADR-07 rest.

**Decision drivers**
- QR-15: the complete fast suite stays below 60 s and needs no infrastructure.
- QR-01: fault injection at every call stays possible.
- Faithfulness: locks, indexes and streams are tested where they really exist.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Only in-process tests with replacements | fast, nothing to start | row locks, `SKIP LOCKED` and consumer groups are not really tested |
| B Only tests against real PostgreSQL and Redis | faithful | slow, Docker needed for every run, fault injection at every call much harder |
| C Both: level 1 in one process on every change, level 2 against real containers before every merge | fast feedback and faithfulness | two configurations that have to stay equal |

**Decision.** Option C, with pytest as the runner. pytest also runs the existing unittest classes unchanged.

- **Level 1, on every change.** All services in one process, called through `httpx.ASGITransport`, with SQLite through
  SQLAlchemy and an in-memory replacement for streams. Fault injection at every call, the planted faults, and the
  architecture checks F01 to F19.
- **Level 2, before every merge and every night.** PostgreSQL and Redis started by Testcontainers. Behaviour that depends
  on them: conditional updates under concurrency (FR-09), several recovery workers (ADR-05), the scenario of QR-21,
  roles that cannot reach other databases (ADR-03). Experiments e1 and e2 against the real system every night.

**Rationale.** Level 1 is where most faults are found, because it can place every fault at every call in seconds. Level 2
exists for the few properties that only the real systems have. Writing statements in the subset of SQL that both
SQLite and PostgreSQL understand keeps the two levels close. Statements that only PostgreSQL knows, such as
`SKIP LOCKED`, are tested only on level 2.

**Consequences**
- *Positive:* the fast suite needs no infrastructure and stays fast.
- *Positive:* the properties that matter most for money are tested on the systems that provide them.
- *Negative:* the two levels can drift apart. A behaviour tested only on level 1 could differ on PostgreSQL.
- *Negative:* level 2 needs Docker (RSK-11) and takes minutes.
- *Reconsider if* level 1 and level 2 disagree more than once. Then level 1 also runs on PostgreSQL.

**Verification.** Level 1: `test_no_single_fault_leaves_anything_broken`, `test_thirty_people_want_one_car`, and the
planted faults of `tests/planted_faults.py`. *Planned:* level 2 as described above.

**Related.** Tests ADR-03, ADR-05, ADR-07 and ADR-12, relies on ADR-13.

---

## Order of implementation

The technology is introduced step by step, one service at a time where possible. After each phase, the complete level-1
suite, the planted faults and the invariants of SRS section 7.3 have to pass. A phase that breaks them is not finished.

```mermaid
flowchart LR
  P0[0 pytest, lock file, continuous integration] --> P1[1 kit on FastAPI and httpx]
  P1 --> P2[2 images and Docker Compose]
  P2 --> P3[3 PostgreSQL, one service at a time]
  P3 --> P4[4 Redis Streams, then the map in Redis]
  P4 --> P5[5 signed tokens with keys]
  P5 --> P6[6 OpenTelemetry]
  P6 --> P7[7 all experiments again]
```

| Phase | Records | Content | Done when |
|---|---|---|---|
| 0 | ADR-16 | pytest as runner, dependencies in a lock file, build on every change | the 104 tests pass under pytest |
| 1 | ADR-13, ADR-12, ADR-10 | modules `web` and `rpc` of the kit on FastAPI and httpx; business code unchanged | all tests pass, e4 and e6 not worse |
| 2 | ADR-14 | images, Compose file, networks, health addresses | the demonstration runs against `docker compose up` |
| 3 | ADR-03, ADR-05 | PostgreSQL with Alembic, first Pricing, last Payments; several recovery workers | level 2 passes, e7 repeated |
| 4 | ADR-07, ADR-08 | relays and consumer groups next to the feeds, readers switched one at a time, then the map | QR-21 scenario passes, e5 repeated |
| 5 | ADR-09 | Ed25519 tokens, withdrawal, internal network | QR-20 met |
| 6 | ADR-15 | traces, metrics, dashboards, alerts | QR-18 met |
| 7 | all | experiments e1 to e7 on the full stack, values of SRS section 9 updated | every value of section 9 met |

Pricing moves first in phase 3 because it is small and reads more than it writes. Payments moves last because it holds
money and its tests are the most demanding. In phase 4 the pulled feeds stay until every reader has switched, so both
ways can be compared on the same events.

---

## Decisions not taken

| Question | Why it is open | Until when |
|---|---|---|
| Kubernetes and several hosts | one host carries the load (ADR-14) | more than one host is needed |
| Encryption between services | planned together with certificates per service (ADR-09) | before operation |
| Workflow engine for the saga | the saga is small (ADR-04) | a second process with the same steps |
| Kafka instead of Redis Streams | the event load is small (ADR-07) | more than about 1,000 events per second |
| Real payment provider | depends on open point 1 of the SRS | before operation |
| Replica and failover of PostgreSQL and Redis | not needed for development | before operation |
| Deletion of personal data across services | retention periods are not yet agreed (SRS section 7.1, FR-41) | before operation |
| Dividing by city | one city fits into one database (ASM-06) | third city |
