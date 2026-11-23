# Architecture Decision Records: Kerb

| | |
|---|---|
| **System** | Kerb, a free-floating car-sharing system for one city |
| **Course** | Advanced Software Architecture |
| **Author** | Bexultan Yerzhanov |
| **Version** | 1.0, 1 December 2026 |
| **Related document** | [SRS.md](SRS.md), the requirements. Identifiers such as FR-19 or QR-03 refer to it. |

## About these records

A record is written for a decision that is expensive to change later, or that a newcomer would question. Each record
has the same parts: context, drivers, options, decision, rationale, consequences, verification, relations.

Three rules apply to all of them:

1. **At least two real options.** An option that nobody would choose is not an option.
2. **Negative consequences are written down**, together with the moment at which the decision should be reconsidered.
3. **Verification is automatic wherever possible.** F01 to F20 are checks in `tests/test_architecture.py`, e1 to e7 are
   experiments in `bench.py`, and their results are in `bench.json`.

All measured values come from one Windows 11 computer with 8 threads, on which all processes and the load generators ran
together. They show relations. They do not predict a production system.

## Overview

| Record | Decision | Main driver | Status |
|---|---|---|---|
| [ADR-01](#adr-01-architecture-style-microservices) | Architecture style: microservices | QR-03, ASM-01 | accepted |
| [ADR-02](#adr-02-service-boundaries-follow-the-rules-that-must-hold-at-once) | Service boundaries follow the rules that must hold at once | FR-09, QR-14 | accepted |
| [ADR-03](#adr-03-one-private-database-per-service) | One private database per service | QR-14, QR-11 | accepted |
| [ADR-04](#adr-04-a-trip-is-an-orchestrated-saga) | A trip is an orchestrated saga | QR-01, QR-17 | accepted |
| [ADR-05](#adr-05-stored-state-repeatable-steps-and-cancellation-marks) | Stored state, repeatable steps and cancellation marks | QR-01, QR-02 | accepted |
| [ADR-06](#adr-06-ending-a-trip-waits-only-for-the-lock) | Ending a trip waits only for the lock | G2, FR-19 | accepted |
| [ADR-07](#adr-07-events-through-an-outbox-and-pulled-feeds) | Events through an outbox and pulled feeds | FR-07, FR-22 | accepted |
| [ADR-08](#adr-08-the-map-is-a-read-model-in-memory) | The map is a read model in memory | QR-10, QR-07 | accepted |
| [ADR-09](#adr-09-one-gateway-locally-verified-tokens-internal-addresses) | One gateway, locally verified tokens, internal addresses | QR-12 | accepted |
| [ADR-10](#adr-10-three-outcomes-time-limit-circuit-breaker-kept-connections) | Three outcomes, time limit, circuit breaker, kept connections | QR-09, FR-36 | accepted |
| [ADR-11](#adr-11-card-data-and-money-only-in-payments) | Card data and money only in Payments | QR-11, CON-01 | accepted |
| [ADR-12](#adr-12-a-small-common-kit-and-a-static-service-table) | A small common kit and a static service table | QR-15, CON-04 | accepted |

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

*Thick arrow: a call that waits for its answer. Dotted arrow: an event that is pulled later. Every service except Map has
its own database. How to read it: only Trips waits for other services, and no service that Trips waits for waits for
another one.*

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
```

Reading the first row from left to right: the choice of separate services leads to separate databases, separate
databases take away the common transaction, and the saga with its repeatable steps is the price for that.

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

**Consequences**
- *Positive:* the failure of Accounts, Pricing, Payments, Damage or Map leaves the end of a trip and most other functions
  intact (e3). Card data is confined to one process. Each service has fewer than 250 lines.
- *Negative:* a start takes 9.5 ms instead of 0.8 ms in one database, about twelve times as long (e4). Nine processes
  have to be operated. Correctness needs a mechanism of its own instead of a transaction.
- *Reconsider if* ASM-01 is wrong. Because the services only know each other by messages, they can be joined into one
  process. The test environment already runs them this way (4.5 ms per start).

**Verification.** F01, F02, experiments e3 and e4.

**Related.** Leads to ADR-02, ADR-03, ADR-04, ADR-09, ADR-10, ADR-12. Risk: RSK-01.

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
`UPDATE ... WHERE state='AVAILABLE'` and a unique index.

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

## ADR-03 One private database per service

**Status:** accepted. **Date:** 1 December 2026.

**Context.** Services that share tables share every change of these tables. Services that share a database server share
its failures and its load.

**Decision drivers**
- QR-14: a schema can be changed without asking other teams.
- QR-11: no query from outside reaches the table of card tokens.
- QR-03: the overload or damage of one database stays in one service.
- CON-04: nothing may have to be installed.

**Options considered**

| Option | For | Against |
|---|---|---|
| A One database, one schema | joins and transactions over everything | no independence, card tokens readable everywhere |
| B One server, one schema with own rights per service | cheaper operation, rights enforced by the server | common failure and common upgrade, joins remain a temptation |
| C One database per service | complete separation | no joins, no common transaction, more to back up |

**Decision.** Option C. Each service opens exactly one SQLite file with write-ahead log and a synchronous write for
every commit. Map has no database at all.

**Rationale.** Option B is a good compromise in production and needs no change of the services, only another connection.
Option C was preferred here, because it makes every forbidden access visible at once: the table does not exist.

SQLite permits one writer at a time. Waiting writers sleep and try again, and some of them starve. Within a service,
writers therefore queue at a lock before they reach SQLite. The effect was measured with 48 customers (e7): 159 instead
of 82 trips per second, and the slowest 5 % of the starts take at least 162 ms instead of 1,208 ms.

**Consequences**
- *Positive:* complete independence of the schemas. Each service can choose another database product.
- *Negative:* questions over several services ("income per model") cannot be answered by a query. A reporting service
  would read the events (ADR-07).
- *Negative:* a backup of all services is not from one moment. After restoring, Trips may know a trip that Payments
  does not. The invariants in SRS section 7.3 find such cases, people decide them.
- *Negative:* one writer per file limits a service. Measured limit: 159 trips per second, required: 7.
- *Reconsider if* a service needs more than one instance that writes. Then it moves to a database server, or the data is
  divided by city (ASM-06).

**Verification.** F03, experiment e7.

**Related.** Follows ADR-02. Takes away the common transaction and thereby causes ADR-04 and ADR-07.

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

**Rationale.** Steps 1 to 4 are short, and a person waits for the result. This is what a call is made for. Steps 5 to 7
can no longer be undone, because the trip has been driven (BR-11). There the saga changes its direction: it no longer
goes back, it only goes on, until it succeeds.

The usual argument against an orchestrator is that it collects business logic. Here it contains the order of the steps
and nothing else: prices, areas, cards and permissions are decided by the services it asks.

**Consequences**
- *Positive:* the process of a trip is readable in 40 lines. An unfinished trip shows its state, the number of attempts
  and the reason.
- *Positive:* there is no chain of waiting. The services that Trips asks never ask anybody else (F05).
- *Negative:* without Trips, no trip can be started or ended (RSK-03).
- *Negative:* a start is visible to others while it is incomplete. The car is in use although the trip may still be
  cancelled. This lasts at most 8 seconds.
- *Reconsider if* a second process needs the same steps, for example station-based rental. Then a workflow engine should
  be considered.

**Verification.** F04, F05, F06, `test_reasons_against_a_start`, `test_car_that_does_not_answer_costs_nothing`,
`test_start_that_takes_too_long_is_cancelled`.

**Related.** Follows ADR-03. Completed by ADR-05, restricted by ADR-06, complemented by ADR-07.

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

**Options considered**

| Option | For | Against |
|---|---|---|
| A Keep the state in memory, undo in an exception handler | simple, usual | a crash forgets everything: money stays blocked, cars stay open |
| B Store a log of all steps and answers, replay it after a crash | general, basis of workflow engines | a lot of machinery, which would have to be written or installed (CON-04) |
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
- *Negative:* marks and finished payments stay in the databases. They may be deleted when no delayed request can arrive any
  more. 30 days are generous.
- *Negative:* one recovery loop per Trips process. After a long outage, bills wait: 960 of them took 5.9 s (RSK-05).
- *Negative:* an unexpected refusal during compensation is repeated forever with growing intervals. This is intended. It
  stays visible in the list of unfinished trips until a person has removed the cause.
- *Reconsider if* steps become long or parallel. Then option B is worth its effort.

**Verification.** F06, `test_no_single_fault_leaves_anything_broken`, `test_no_crash_at_a_write_leaves_anything_broken`,
`test_delayed_hold_after_cancellation_is_refused`, `test_delayed_take_after_cancellation_is_refused`,
`test_cancellation_overtakes_a_hold_in_progress`, experiments e1 and e2.

**Related.** Completes ADR-04, needs ADR-10 (three outcomes) and ADR-11 (keys).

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

**Rationale.** The lock is the only step that the customer can influence: park elsewhere, close the door, try again. The
price and the charge do not need the customer. The risk of a declined card exists in option A as well, because the trip
has already been driven, and the hold of 50 EUR (BR-05) limits it.

The reverse case was examined too. If the lock does not answer, the trip stays in LOCKING. The time is already fixed, so
the customer does not pay for the wait.

**Consequences**
- *Positive:* with Accounts, Pricing, Payments, Damage and Map stopped one after the other, ending works in every case (e3).
- *Positive:* the answer takes 5.7 ms instead of the sum of three services, and stays at 5.2 ms while Payments hangs (e6).
- *Negative:* a trip without a bill exists for a moment, usually below 0.3 s. The app has to show this state.
- *Negative:* a customer can start another trip while a bill is still open (RSK-07).
- *Reconsider if* losses from declined late charges exceed the cost of a higher hold.

**Verification.** F07, `test_ending_needs_only_fleet`,
`test_time_stops_when_the_customer_ends_not_when_the_bill_is_made`, experiments e3 and e6.

**Related.** Restricts ADR-04, possible because of ADR-05.

---

## ADR-07 Events through an outbox and pulled feeds

**Status:** accepted. **Date:** 1 December 2026.

**Context.** Four reactions do not belong to the trip itself: the map follows Fleet, Fleet follows Damage, Damage follows
Trips, Accounts follows Payments. They may be late, but they must not be lost and must not take effect twice. A debt that
is counted twice would close an account forever.

**Decision drivers**
- FR-07, FR-22: no event lost, none effective twice.
- QR-06: at most one second late.
- CON-04: no infrastructure to install.
- QR-03: the publisher does not depend on the readers.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Direct call to each interested service | immediate | the publisher knows and needs its readers; a crash between commit and call loses the message |
| B Message broker | immediate, many readers, proven | one more system to install, operate and secure; the crash between commit and sending remains and needs an outbox anyway |
| C Outbox table, readers pull it through an internal address | event and change in one transaction, nothing to install, a reader can start again from any position | delay of the pulling interval, constant small requests |

**Decision.** Option C. The event is written in the same transaction as the change. Each reader asks every 0.2 s for the
events after its own position, at most 500 at once. It stores the effect and the new position in one transaction.

**Rationale.** The outbox solves the crash between commit and sending, and option B would need it as well. Once it exists,
reading it directly costs less than a broker. Storing the position together with the effect makes every event effective
exactly once, although it may be transmitted several times.

A pulled feed has one more advantage here: a reader without memory, such as the map, simply starts at zero (ADR-08).

**Consequences**
- *Positive:* the publisher does not know its readers. A new one, for example reporting, changes nothing in existing
  services.
- *Positive:* if the reader is down, the events wait. If the publisher is down, the readers keep their last state.
- *Negative:* the delay is up to one interval. Measured on the map: 185 ms, 95 % below 213 ms (e5).
- *Negative:* the order is only guaranteed within one publisher. No reader here needs more.
- *Negative:* events are never deleted so far (RSK-06), and five readers ask about 25 times per second even at night.
- *Reconsider if* a reaction has to be faster than the interval, or if there are more than about twenty readers. Then a
  broker is fed from the same outbox.

**Verification.** F04, `test_event_and_change_belong_together`, `test_an_event_takes_effect_once`,
`test_effect_and_position_belong_together`, `test_long_feeds_are_read_in_parts`.

**Related.** Follows ADR-03, complements ADR-04, basis of ADR-08.

---

## ADR-08 The map is a read model in memory

**Status:** accepted. **Date:** 1 December 2026.

**Context.** The map is by far the most frequent request, estimated at 30 views per trip (ASM-03). The truth about cars
lies in Fleet, which also decides reservations and unlocks cars.

**Decision drivers**
- QR-10: people who look do not slow down people who reserve.
- QR-03: the map survives an outage of Fleet, and Fleet survives an outage of the map.
- QR-07: capacity can be added without touching Fleet.
- QR-06: at most one second old.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Fleet answers the map from its own database | always up to date, no further service | looking competes with reserving for the same process |
| B Own service with own database, filled by events | survives a restart without replay | a second database to operate, for data that can be rebuilt at any time |
| C Own service that keeps free cars in memory, filled by events | nothing to back up, any number of instances | replay after each start, memory instead of disk |

**Decision.** Option C. Cars lie in a grid with cells of 0.01 degrees. An instance reads the feed of Fleet from the
beginning and then every 0.2 s. Two instances run by default, and they do not know each other.

**Rationale.** The expected reason for option C was speed. The measurement (e5) did not confirm it: one instance of the map
answers 1,216 views per second, and Fleet with an index answers 1,082. Producing the answer costs more than finding the
cars. The reason that did survive the measurement is independence:

| While the map is viewed at full load | Reservation, median | Reservation, 95 % below |
|---|:-:|:-:|
| nobody looks at the map | 2.0 ms | 2.5 ms |
| **map as its own service** | **2.4 ms** | **2.8 ms** |
| map answered by Fleet | 6.0 ms | 8.9 ms |

Capacity can be added without touching Fleet: 1,216 views per second with one instance, 2,023 with two, 2,832 with four.
The growth is below proportional, because the load generators and all services shared the 8 threads.

Staleness does not harm correctness. Whoever selects a car that has just been taken receives a refusal from Fleet, which
alone decides (FR-09).

**Consequences**
- *Positive:* looking at the map hardly affects reserving. The map works while Fleet is down, with its last state.
- *Positive:* no backup, no schema, no migration.
- *Negative:* a car can be shown although it was taken up to about 0.2 s ago.
- *Negative:* an instance that has just started shows an incomplete map. Replaying 100,000 events takes 5.3 s. The replay
  grows with time (RSK-06). *Planned:* a snapshot in the feed, so that an instance starts with the last state of each car.
- *Negative:* an instance takes requests before its replay is finished. *Planned:* it reports readiness only afterwards.
- *Reconsider if* the number of cars exceeds what fits into memory, which is far away: 4,000 cars need a few megabytes.

**Verification.** F08, `test_map_keeps_its_last_state_while_fleet_is_down`,
`test_map_is_complete_again_after_a_restart`, experiment e5.

**Related.** Follows ADR-07.

---

## ADR-09 One gateway, locally verified tokens, internal addresses

**Status:** accepted. **Date:** 1 December 2026.

**Context.** Seven services offer addresses for customers, for staff and for each other. `take` unlocks a car without
asking for money and must never be reachable from outside. Each request needs an identity, and no service except Accounts
knows passwords.

**Decision drivers**
- QR-12: internal addresses do not exist outside.
- QR-03: an outage of Accounts must not lock out customers who are signed in.
- FR-34: misuse is stopped before it reaches a service.
- QR-04: no additional call per request.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Each service is reachable and checks the identity itself | no central part | seven doors instead of one; each service needs the secret of the tokens and a rate limit |
| B Gateway asks Accounts for each request | tokens can be withdrawn at once | Accounts becomes necessary for everything |
| C Gateway verifies signed tokens itself, passes the identity on in headers, and knows a list of permitted addresses | one door, no call, works without Accounts | a token cannot be withdrawn before it expires; the gateway is needed for everything |

**Decision.** Option C. The gateway has a table with nine public beginnings of addresses. Everything else is answered with
404, also `/internal`. Identity headers from outside are not passed on. Services accept identity headers only together
with a key that the gateway and the services share. Addresses for services additionally require the name of a calling
service.

**Rationale.** A list of what is permitted fails safely: a forgotten entry is an address that does not work. A list of what
is forbidden fails the other way round. The second line of defence, the key, protects against somebody who already is
inside the network but is not a service.

**Consequences**
- *Positive:* with Accounts stopped, signed-in customers see the map, reserve and end trips (e3).
- *Positive:* one place for rate limits, and the customer sees one address.
- *Negative:* a stolen token is valid until it expires, 12 hours (RSK-09). *Planned:* 15 minutes with renewal.
- *Negative:* all services share one key (RSK-08). A service that has been taken over can call all others. *Planned:*
  certificates per service, so that only Trips may call Payments.
- *Negative:* the gateway is a single point of failure. It keeps no state apart from the rate limit, so a second one
  behind a load balancer is possible at any time.
- *Negative:* traffic is not encrypted in this project.
- *Reconsider if* other companies use the interface. Then they need their own keys, limits and versions.

**Verification.** F09, F10, `test_internal_addresses_do_not_exist_outside`,
`test_identity_comes_only_from_a_valid_token`, `test_nothing_works_without_the_key_of_the_gateway`,
`test_customers_cannot_use_internal_addresses`.

**Related.** Follows ADR-01.

---

## ADR-10 Three outcomes, time limit, circuit breaker, kept connections

**Status:** accepted. **Date:** 1 December 2026.

**Context.** A call inside one process either returns or raises. A call over a network has a third outcome: silence. A
slow service is more dangerous than a dead one, because it holds threads and loops of others. And each new connection
costs time.

**Decision drivers**
- QR-09: a hanging service must not delay uninvolved trips.
- FR-17: the saga must know whether a step certainly did not happen.
- FR-36: requests that change something are never sent twice by accident.
- QR-04: response time.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Plain calls with a time limit, every error is an exception | simple | a refusal and silence look the same, so the saga cannot decide between undoing and repeating; a hanging service costs the time limit again and again |
| B As A, plus three outcomes and a circuit breaker | definite and unknown outcomes are separated, hanging services cost almost nothing | state in each process, a short phase in which a recovered service is still avoided |
| C A separate network process next to each service (service mesh) | no code in the services, uniform for all languages | doubles the number of processes; cannot know which outcome is definite for the business |

**Decision.** Option B in 130 lines of the common kit:

- **Outcomes.** An *answer* (done), *Refused* (certainly not done, with a reason), *Unavailable* (unknown). Only Refused
  permits the saga to undo at once. Unavailable means: repeat.
- **Time limit** of 2 seconds for each call.
- **Circuit breaker** per target: after three failures in a row, calls fail at once for 2 seconds. Refusals do not count.
- **Kept connections.** Before sending, the connection is checked for having been closed by the other side. If it breaks
  while in use, the request is repeated only if repeating is harmless.
- **Several instances** are asked in turn. The next one is tried only if the connection was refused, that is, if nothing
  was sent.

**Rationale.** Each part was measured with and without.

| Part | Without | With | Experiment |
|---|---|---|---|
| Circuit breaker: uninvolved trip while Payments hangs | 35.5 s | 1.3 s | e6 |
| Circuit breaker: failed start while Payments hangs, median | 2,040 ms | 5 ms | e6 |
| Kept connections: start of a trip, median | 51.6 ms | 9.5 ms | e4 |

Two faults of earlier versions led to this form. The gateway first repeated every request on a dead connection, and a
damage report could be recorded twice. It then opened a new connection for every change, which on the development
computer cost up to 25 ms each. The check before sending solves both.

**Consequences**
- *Positive:* a hanging service costs its callers almost nothing.
- *Negative:* after a recovery, a service is avoided for up to 2 seconds. One probing call per phase still waits for the
  time limit (95 % value of a failed start: 2,031 ms).
- *Negative:* the breaker lives in the memory of each process. Two gateways would learn about an outage separately.
- *Negative:* 2 seconds are too short for a slow payment provider. The step is then repeated, which is harmless because of
  ADR-05, but costs time.
- *Reconsider if* services are written in several languages. Then option C saves repeated implementation.

**Verification.** F11, `test_three_outcomes_of_a_call`, `test_breaker_opens_and_closes_again`,
`test_refusals_do_not_open_the_breaker`, `test_dead_connection_is_noticed_before_sending`,
`test_connection_that_dies_while_in_use_is_repeated_only_for_reading`, experiments e4 and e6.

**Related.** Follows ADR-01, needed by ADR-05.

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

## ADR-12 A small common kit and a static service table

**Status:** accepted. **Date:** 1 December 2026.

**Context.** Seven services need the same technical parts: HTTP, database access, calls, events, tokens. Common code
couples services, and copied code repeats mistakes. The services also have to find each other.

**Decision drivers**
- QR-14: a change of one service must not force others to be released.
- QR-15: all services can run in one process for tests.
- CON-04: standard library only.

**Options considered**

| Option | For | Against |
|---|---|---|
| A Each service brings its own technical code | complete independence, any language | six mistakes instead of one; the saga depends on all of them treating outcomes alike |
| B Common kit without business knowledge | one implementation of the difficult parts, tests can replace the network in one place | an incompatible change of the kit affects all services |
| C Common kit including business objects (Car, Trip, ...) | less conversion | a distributed monolith: every new attribute is a release of all services |

For finding each other, a registry service was compared with a static table. A registry would be one more part that must
never fail, for a set of services that changes a few times a year.

**Decision.** Option B, with a static table of addresses that the launcher passes to each process. The kit has five files
(`web`, `db`, `rpc`, `events`, `token`) and contains no word of the business.

**Rationale.** The difference between B and C is decisive, and it can be checked automatically: the words car, trip,
tariff, price, payment, fleet and damage do not occur in the kit. The kit is small enough to be copied if a team
wants to leave it.

**Consequences**
- *Positive:* a test can place a fault at any call, because all calls pass one function. The suite of more than 100 tests
  takes about 15 s without any real network.
- *Negative:* a security fix in the kit has to be released seven times.
- *Negative:* a static table does not know whether an instance is alive. The caller finds out by trying (ADR-10).
- *Negative:* all services are bound to Python as long as they use the kit. The interface, JSON over HTTP, is not.
- *Reconsider if* instances come and go automatically. Then the table is replaced by the name service of the platform.

**Verification.** F13, F14.

**Related.** Follows ADR-01, supports ADR-10.

---

## Decisions not taken

| Question | Why it is open | Until when |
|---|---|---|
| Container platform and deployment | depends on the operator, not on the structure | before operation |
| Encryption between services | planned together with certificates per service (ADR-09) | before operation |
| Monitoring and tracing over services | the list of unfinished trips covers the most important case | second version |
| Deletion of events, marks and positions | retention periods are not yet agreed (SRS section 7.1) | before operation |
| Dividing by city | one city fits into one database (ASM-06) | third city |
