# Software Requirements Specification: Kerb

| | |
|---|---|
| **System** | Kerb, a free-floating car-sharing system for one city |
| **Course** | Advanced Software Architecture |
| **Author** | Bexultan Yerzhanov |
| **Version** | 1.0, 8 December 2026 |
| **Status** | Baseline. Requirements marked *(planned)* are specified but not implemented. |
| **Related document** | [ADR.md](ADR.md), the architecture decisions that answer these requirements |

**Contents:** 1 Introduction · 2 Overall description · 3 Business rules · 4 Use cases · 5 Functional requirements ·
6 State models · 7 Data · 8 Interfaces · 9 Quality requirements · 10 Load · 11 Risks and open points ·
12 Traceability · 13 Verification and acceptance

---

## 1. Introduction

### 1.1 Purpose

This document specifies what Kerb must do and how well it must do it. It is written for the developers who build the
system, the testers who check it, the operators who run it, and the reviewers of the course. The structure, the
technologies and the reasons for them are recorded in [ADR.md](ADR.md). Section 2.7 only names the operating
environment that results from them, because operators and testers need to know it.

### 1.2 Scope

Kerb lets a registered customer find a free car on a map, reserve it, unlock it, drive, and leave it on any public
parking space inside the service area. The price is calculated by the minute and charged to a card. Staff add cars and
tariffs, verify driving licences, handle damage reports and watch trips that could not be completed at once.

**Included:** registration, identification, map, reservation, trip, price, payment, debt, damage, operations,
monitoring.

**Excluded:** the hardware in the car, the driving itself, insurance cases, accounting, marketing, routing and
navigation, charging and cleaning tours, and the payment provider. Two of these, the car and the payment provider, are
neighbouring systems and are simulated (section 8.4).

### 1.3 Definitions

| Term | Meaning in this document |
|---|---|
| **Car** | A shared vehicle with a position, a charge level and a state. |
| **Customer** | A registered person. Being registered does not yet mean being allowed to drive. |
| **Staff** | An employee of the operator with a separate role. |
| **Reservation** | The exclusive, free-of-charge right to unlock one car within 15 minutes. |
| **Trip** | Everything between the request to unlock and the final state of the payment. A trip that never began is also recorded, as cancelled. |
| **Hold** | An amount blocked on a card before the trip. It is not a charge. |
| **Charge** | Money that is actually taken from a card. |
| **Debt** | A trip whose charge was declined and that has not been paid since. |
| **Service area** | The rectangle in which a trip may end. |
| **Serious damage** | Damage after which nobody may drive the car until it has been checked. |
| **Saga** | A sequence of steps in different services that is either completed or undone step by step. |
| **Compensation** | The step that undoes another step of a saga. |
| **Unknown outcome** | A request without an answer. It may have been carried out or not. |
| **At rest** | No trip is in an intermediate state and all events have been processed. |
| **Outbox** | A table in the database of a service. An event is written into it in the same transaction as the change it reports. |
| **Relay** | The part of a service that copies new rows of its outbox into the event stream of that service. |
| **Stream** | An ordered, append-only list of events in Redis, one for each publishing service. |
| **Consumer group** | The readers of one service on one stream. Redis remembers which events the group has received and acknowledged. |
| **Read model** | A copy of data that is shaped for reading and can be rebuilt from events at any time. |
| **Container** | A running image with one service or one piece of infrastructure, started by Docker. |
| **Trace** | The record of one request across all services that took part in it, with the time spent in each. |

### 1.4 Conventions

- **Identifiers.** FR = functional requirement, QR = quality requirement, BR = business rule, UC = use case,
  CON = constraint, ASM = assumption, RSK = risk. Identifiers are permanent and are never reused, also when an entry is
  withdrawn.
- **Wording.** *Shall* marks a binding requirement. Every requirement states one thing that can be checked.
- **Priority.** **M** must: without it, the system cannot be operated. **S** should: needed soon after the start.
  **C** could: useful, postponable.
- **Fit criterion.** The observation that decides whether a requirement is met.

### 1.5 References

| Ref. | Source |
|---|---|
| [1] | Bundesverband CarSharing, *Datenblatt CarSharing-Statistik 2026*, as of January 2026. <https://carsharing.de/sites/default/files/download/2026-03/Datenblatt%20Carsharing-Statistik%202026.pdf> |
| [2] | Regulation (EU) 2016/679 (GDPR), in particular Articles 5 and 25 |
| [3] | `bench.json` in this project: the measurements of the prototype quoted in sections 9 and 10 |
| [4] | W3C Trace Context, the format in which a trace is passed between services (section 8.6) |

---

## 2. Overall description

### 2.1 The problem

In January 2026, 24,800 free-floating cars of six providers stood in 53 German municipalities, 9.5 % fewer than a year
before [1]. The business depends on cars that stand at the roadside without any employee nearby. From this follow four
difficulties, and they shape the whole specification:

1. **A trip spans things that cannot be changed together.** Money is blocked by a payment provider, a door is opened by
   radio, and a record is written in a database. There is no common transaction over a bank, a door and a database.
2. **Each of these can fail or stay silent at the worst moment.** The car stands in a garage without reception, the
   payment provider needs ten seconds, a process is restarted.
3. **Every mistake is expensive in a different way.** A double charge costs trust. An unlocked car without a trip costs
   a car. A trip that cannot be ended keeps a person standing in the rain while the minutes are counted.
4. **The parts live differently.** The map is read constantly and may be a second old. Payment data must be seen by as
   few people and programs as possible. Tariffs change every month, the record of a trip never.

### 2.2 Goals

| Goal | The system succeeds if ... | Requirements |
|---|---|---|
| **G1 No half trips** | at rest, money, door and record always tell the same story | QR-01, QR-02, QR-21 |
| **G2 Nobody is trapped in a trip** | ending works although other parts are down | QR-03, FR-19 |
| **G3 One failure stays one failure** | the failure of one part leaves the others usable | QR-03, QR-09 |
| **G4 Little sees the money** | exactly one part knows payment cards | QR-11, QR-20 |
| **G5 Parts change separately** | a part can be replaced without touching the others | QR-14, QR-19 |
| **G6 Problems are seen before customers report them** | operations can see where a trip waits and why | QR-17, QR-18 |

### 2.3 System context

```mermaid
flowchart LR
  C([Customer]) -->|find, reserve, drive, pay| K[Kerb]
  P([Passer-by with account]) -->|report damage| K
  S([Staff]) -->|cars, tariffs, licences, damage, open trips| K
  O([Operations]) -->|dashboards, traces, alerts| K
  K -->|hold, charge, void| B[(Payment provider)]
  K -->|lock, unlock| V[(Car)]
  V -->|position, charge level| K
```

### 2.4 User classes

| User | Frequency | Needs most | Technical knowledge |
|---|---|---|---|
| **Customer, before the trip** | several times a week, on a phone, in a hurry | a correct map and a car that opens | none |
| **Customer, at the end** | after each trip | to be released from the trip, whatever else is broken | none |
| **Reporter of damage** | rarely | a form that takes ten seconds | none |
| **Operations** | all day, at a desk | to see what is stuck and why | medium |
| **Pricing manager** | monthly | a new tariff that does not touch running trips | low |
| **Developer** | daily | to start the whole system with one command and test a change in seconds | high |

### 2.5 Constraints

| ID | Constraint | Origin |
|---|---|---|
| **CON-01** | Card numbers shall never reach the system. The payment provider replaces them with a token in the app. | rules of the card industry |
| **CON-02** | Personal data shall be limited to what a purpose requires, and kept apart by purpose. | [2] Articles 5 and 25 |
| **CON-03** | There is no common transaction with the payment provider or with a car. | nature of the neighbours |
| **CON-04** | All amounts of money shall be whole cents. | accounting |
| **CON-05** | Every component shall be available under an open-source licence and shall run in containers, all of them together on one computer for development. | course project: no licence costs, same setup for every developer |

### 2.6 Assumptions

Assumptions are not facts. Each one names what would change if it turned out to be wrong.

| ID | Assumption | If wrong |
|---|---|---|
| **ASM-01** | The operator employs several teams (customers, fleet, trips and money, map) that release independently. | The main reason for separate services disappears. A single application with modules would then be cheaper (ADR-01). |
| **ASM-02** | A car makes 5 trips per day, and the busiest hour holds 12 % of them. | The load in section 10 changes proportionally. The reserve is more than twenty-fold. |
| **ASM-03** | A customer opens or moves the map 30 times per trip. | More instances of the map are started. |
| **ASM-04** | The payment provider recognises a repeated key and does not carry out the same operation twice. | FR-21 could not be met by any design on this side. |
| **ASM-05** | A car remembers the last command and can be asked for its lock state. | Locking could not be repeated safely. |
| **ASM-06** | One city fits into one database per service. | Trips and Fleet are divided by city, see ADR-03. |
| **ASM-07** | Redis keeps an acknowledged stream entry after a restart (append-only file, written to disk every second). | Up to one second of events is sent again from the outboxes. The relays can do this, so nothing is lost (ADR-07). |
| **ASM-08** | Docker is available on every computer that runs the whole system. | The in-process test level still works without it (ADR-16). |

### 2.7 Operating environment

The technologies below are the result of the decisions in [ADR.md](ADR.md). They are listed here so that operators and
testers know what has to run. The reasons are in the records named in the last column.

| Part | Technology | Version | Decided in |
|---|---|---|---|
| Language and runtime | Python | 3.12 or newer | ADR-13 |
| Web framework of every service | FastAPI with Pydantic, served by Uvicorn | current | ADR-13 |
| Calls between services | httpx, with the outcomes and the circuit breaker of the common kit | current | ADR-10 |
| Databases | PostgreSQL, one database and one login role per service | 16 | ADR-03 |
| Database access and schema changes | SQLAlchemy 2 Core, psycopg 3, Alembic | current | ADR-03 |
| Events | Redis Streams, fed from a transactional outbox | Redis 7 | ADR-07 |
| Read model of the map | Redis geospatial index | Redis 7 | ADR-08 |
| Identity tokens | JSON Web Tokens signed by Accounts with Ed25519, verified with PyJWT | current | ADR-09 |
| Containers | Docker images, started together with Docker Compose | current | ADR-14 |
| Monitoring | OpenTelemetry, Jaeger, Prometheus, Grafana | current | ADR-15 |
| Tests | pytest, Testcontainers | current | ADR-16 |
| User interface | a current version of Chrome, Firefox, Safari or Edge | | |

```mermaid
flowchart LR
  U([Customers and staff]) -->|HTTPS| GW[Gateway]
  subgraph Host[One host with Docker Compose]
    GW --> SV[Seven services]
    SV --> PG[(PostgreSQL)]
    SV <--> RD[(Redis)]
    SV --> OT[OpenTelemetry Collector]
    OT --> MON[Jaeger, Prometheus, Grafana]
  end
  SV --> BK[(Payment provider)]
  SV --> CR[(Cars)]
```

---

## 3. Business rules

| ID | Rule | Reason |
|---|---|---|
| **BR-01** | Only a customer with a verified driving licence and without debts may start a trip. | liability, unpaid trips |
| **BR-02** | A reservation is free and lasts 15 minutes. | enough for the walk, too short to block cars |
| **BR-03** | A customer has at most one reservation and at most one running trip. | fairness, misuse |
| **BR-04** | A car with less than 15 % charge, or with open serious damage, cannot be reserved. | safety |
| **BR-05** | Before a trip, 50 EUR are blocked on the card. | limits the loss from a card without cover |
| **BR-06** | A trip may only end inside the service area: latitude 51.28 to 51.40, longitude 12.28 to 12.48. | the car must be usable for the next customer |
| **BR-07** | The price is the unlocking fee plus each started minute, with a maximum for each day of 24 hours. | published tariff |
| **BR-08** | The tariff that was valid at the start of the trip applies to the whole trip. | the customer agreed to that price |
| **BR-09** | Time is counted until the customer ends the trip, not until the system has processed it. | delays of the system are not paid by customers |
| **BR-10** | A trip is charged at most once. | trust, law |
| **BR-11** | A trip that has been driven cannot be undone. If the charge is declined, it becomes a debt. | the service has been delivered |
| **BR-12** | Serious damage takes the car out of service, but never during a running trip. | a moving car cannot be taken away |

---

## 4. Use cases

```mermaid
flowchart LR
  C([Customer]) --- U1(UC-01 Find and reserve) & U2(UC-02 Start a trip) & U3(UC-03 End a trip) & U4(UC-04 Settle a debt) & U6(UC-06 Register)
  P([Any signed-in person]) --- U5(UC-05 Report damage)
  S([Staff]) --- U6 & U7(UC-07 Change the tariff) & U8(UC-08 Resolve a stuck trip)
  U2 -.->|needs| U1
  U3 -.->|may lead to| U4
```

### **UC-01** Find and reserve a car

| | |
|---|---|
| **Actor** | Customer |
| **Precondition** | The customer is signed in (only for step 3). |
| **Trigger** | The customer opens the app. |
| **Result** | One car is reserved for this customer for 15 minutes. |

**Main flow**
1. The app sends the position. The system shows at most 30 free cars nearby, nearest first.
2. The customer selects a car.
3. The customer reserves it. The system confirms the reservation and its end.
4. The car disappears from the map of everybody else.

**Alternative flows**
- *3a Somebody else was faster.* The system refuses. The map is refreshed. No trace remains.
- *3b The customer already has a reservation.* The system refuses and keeps the existing one.
- *4a The customer changes the plan.* The customer releases the car, and it is free at once.
- *4b Nothing happens for 15 minutes.* The reservation ends by itself.

### **UC-02** Start a trip

| | |
|---|---|
| **Actor** | Customer |
| **Precondition** | The car is reserved by this customer. |
| **Result** | Either the car is unlocked, the money is blocked and the trip is running, or nothing has changed. |

**Main flow**
1. The customer asks to unlock the car.
2. The system records the trip as *starting*, before anything else happens.
3. The system checks the permission to drive (BR-01) and notes the valid tariff (BR-08).
4. The system blocks 50 EUR on the card (BR-05).
5. The system unlocks the car.
6. The system records the trip as *active* and tells the customer.

**Alternative flows**
- *3a Licence not verified, or debt.* The trip is cancelled with this reason.
- *4a The card is declined.* The trip is cancelled with this reason.
- *5a The car does not answer.* The hold is released, the trip is cancelled, and the reservation stays.
- *5b The reservation has ended meanwhile.* As 5a, without a reservation.
- *3b, 4b, 5c No answer: the outcome is unknown.* The system repeats the step. If the start takes longer than 8 seconds,
  it undoes every step that may have happened, and cancels.
- *2a to 6a The system itself is interrupted.* After the restart, the trip is continued or undone without any action of
  the customer.
- *1a The customer taps twice, or the answer was lost and the app repeats the request.* The running trip is returned.
  There is no second trip.

### **UC-03** End a trip

| | |
|---|---|
| **Actor** | Customer |
| **Precondition** | The trip is active. |
| **Result** | The car is locked and free for others. The customer is released from the trip. The bill follows. |

**Main flow**
1. The customer ends the trip. The system records the time and the position (BR-09).
2. The system checks the service area (BR-06) and locks the car.
3. The customer is told that the trip has ended.
4. In the background, the system calculates the price and charges the card.
5. The trip is completed.

**Alternative flows**
- *2a Outside the service area.* The trip continues, the time of step 1 is discarded, and the reason is shown.
- *2b The car or Fleet does not answer.* The end stays recorded with its time, and locking is repeated until it succeeds.
- *4a Price or payment is not available.* Nothing changes for the customer. Step 4 is repeated with growing intervals.
- *4b The charge is declined.* UC-04.
- *4c The answer of the payment provider is lost.* The charge is repeated with the same key and takes effect once.

### **UC-04** Settle a debt

| | |
|---|---|
| **Actor** | Customer |
| **Precondition** | The charge of a driven trip was declined. |
| **Result** | The debt is paid and the account is open again. |

**Main flow**
1. The system marks the trip as unpaid, returns the blocked amount and closes the account for new trips.
2. The customer sees the open amount and stores another card.
3. The customer pays. The system charges the amount once and opens the account.

**Alternative flows**
- *3a The card is declined.* The debt remains and the customer is told.
- *3b The same payment is sent twice.* The second one is refused, because there is no debt any more.

### **UC-05** Report damage

| | |
|---|---|
| **Actor** | Any signed-in person, also one who only walks past |
| **Result** | The report is recorded together with the last driver. Serious damage takes the car out of service. |

**Main flow**
1. The person selects the car, the severity and writes a sentence.
2. The system records the report with the customer who drove last.
3. If the damage is serious and nobody drives the car, it is blocked and disappears from the map.

**Alternative flows**
- *3a The car is reserved.* The reservation ends and the car is blocked.
- *3b The car is in use.* The trip continues. The car is blocked when the trip ends.
- *3c Several serious reports.* The car stays blocked until the last one is closed.

### **UC-06** Register and be verified

1. A person registers with e-mail address, password, name and licence number.
2. The person signs in and stores a card as a token of the payment provider (CON-01).
3. Staff check the licence and verify the account.

*1a* The address is already registered: the system refuses. *2a* Wrong password: the answer does not reveal whether the
address exists. *2b* The person signs out on all devices: every token issued before stops working (FR-43).

### **UC-07** Change the tariff

1. Staff enter unlocking fee, price per minute, daily maximum and the beginning of validity.
2. From that moment, new trips use the new tariff. Running trips keep theirs (BR-08).

### **UC-08** Resolve a trip that is stuck

1. Staff open the list of unfinished trips. Each row shows the state, the number of attempts and the last reason.
2. Staff open the trace of the trip and see which service it waits for (FR-44).
3. Staff repair the cause, for example by restarting a service.
4. The trip continues by itself, and the row disappears. Nobody edits data by hand.

---

## 5. Functional requirements

Verification of each requirement: section 12.

### 5.1 Accounts

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-01** | The system shall register a person with a unique e-mail address and store the password only as a salted, slow hash. | a stolen database must not reveal passwords | second registration with the address in other case: refused; two equal passwords: different hashes | M |
| **FR-02** | The system shall issue a signed identity token with an expiry after a correct sign-in. A wrong password and an unknown address shall produce the same answer. | identity without asking a service at every request | changed, foreign and expired tokens are not accepted | M |
| **FR-03** | Only customers whose licence has been verified by staff shall be able to start a trip. | BR-01 | start before verification: cancelled with this reason; after it: active | M |
| **FR-04** | A customer with a debt shall not be able to start a trip. | BR-01 | start with a debt: cancelled with this reason | M |

### 5.2 Map

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-05** | The system shall show the free cars near a position, nearest first, at most 30. | a useful first screen | order, limit, and correct results across grid borders and around zero | M |
| **FR-06** | Cars that cannot be reserved (BR-04, reserved, in use, blocked) shall not be shown. | no disappointed customers | a car with 14 % is missing, with 15 % it is shown | M |
| **FR-07** | The map shall follow every change of a car, shall keep its last state while the source is down, and shall be complete again after a restart. | a slightly old map is better than none | changed state and position are visible; nothing is lost during an interruption | M |

### 5.3 Reservation

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-08** | A customer shall be able to reserve an available car for 15 minutes. | BR-02, BR-04 | end of the reservation is 900 s ahead; unusable and unknown cars are refused | M |
| **FR-09** | If several customers want one car at the same moment, exactly one shall get it. | one car, one key | 30 simultaneous requests: 1 success, 29 refusals | M |
| **FR-10** | A customer shall have at most one reservation. | BR-03 | second reservation: refused, the other car stays free | M |
| **FR-11** | A customer shall be able to release the own reservation, and only that one. | courtesy to others | release by somebody else: refused | S |
| **FR-12** | A reservation shall end by itself after 15 minutes, and the car shall reappear on the map. | BR-02 | after 901 s another customer can reserve; an ended reservation cannot start a trip | M |

### 5.4 Start of a trip

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-13** | A trip shall become active only if the customer may drive, a tariff is valid, the money is blocked and the car is unlocked. Otherwise it shall be cancelled with a reason that a customer understands. | BR-01, BR-05 | each missing condition leads to *cancelled* with its own reason | M |
| **FR-14** | A cancelled start shall leave nothing behind: no hold, no unlocked car. This shall also hold if a delayed request arrives after the cancellation. | CON-03 | a late hold or a late unlock is refused | M |
| **FR-15** | A repeated request to start the same car shall return the running trip. A customer shall have at most one running trip. | BR-03, double taps | six simultaneous requests: one trip, six equal answers | M |
| **FR-16** | A short interruption shall be bridged by repetition. A start that takes longer than 8 seconds shall be cancelled. | nobody waits longer in front of a closed car | both cases end in *active* or *cancelled*, never in between | M |
| **FR-17** | After a fault or a crash at any point, the system shall bring the trip into a final or active state by itself, so that money, car and record agree. | G1 | fault injection at every remote call and every state change (QR-01) | M |

### 5.5 End of a trip and payment

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-18** | The driver, and nobody else, shall be able to end the trip inside the service area. Ending twice shall change nothing. | BR-06 | each of the four borders refuses; after a refusal the trip is active again | M |
| **FR-19** | Ending a trip shall need no other service than Trips and Fleet. The time shall stop at the request of the customer. | G2, BR-09 | with all other services down, the trip ends and the car is free; the late bill counts the early time | M |
| **FR-20** | The price shall be calculated with the tariff that was valid at the start. | BR-08 | a tariff change during the trip has no influence | M |
| **FR-21** | A trip shall be charged exactly once if it is completed, and never if it is cancelled. | BR-10 | lost answers and a crash between provider and own record: one charge | M |
| **FR-22** | A declined charge shall make the trip unpaid, return the blocked amount and create exactly one debt. | BR-11 | state *unpaid*, no open hold, debt counted once although the event may be read twice | M |
| **FR-23** | The customer shall be able to see and pay a debt, also with another card. Afterwards the account shall be open. | UC-04 | one charge, second payment refused, next start possible | M |

### 5.6 Pricing

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-24** | Staff shall be able to add tariffs with a beginning of validity. Amounts shall be whole, non-negative cents. | CON-04, UC-07 | a future tariff is not used before its time; 1.5, −1 and text are refused | M |
| **FR-25** | The price shall follow BR-07, counting started minutes and at least one. | published tariff | boundary values at 1, 203, 204, 1,440, 1,441 and 2,880 minutes | M |

### 5.7 Damage

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-26** | Any signed-in person shall be able to report minor damage. The car shall stay in service. | scratches do not stop the business | car state unchanged, report listed | S |
| **FR-27** | Serious damage shall take the car out of service: at once if it is free or reserved, after the trip if it is in use. | BR-12 | three initial states lead to *blocked* at the specified moment | M |
| **FR-28** | The car shall return to service when the last serious report has been closed, not earlier. | several people report the same or different damage | two reports: blocked after the first closing, available after the second | M |
| **FR-29** | Each report shall record the customer who drove last. | liability | after two trips, the second driver is recorded | S |

### 5.8 Operations and access

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-30** | Staff shall be able to add cars, list them and mark a car as unreachable. | daily work | invalid charge, position or plate: refused | M |
| **FR-31** | Staff shall see every unfinished trip with state, attempts and reason. Intervals between attempts shall grow up to 10 seconds. | UC-08 | intervals 0.25, 0.5, 1, 2, 4, 8, 10, 10 s; an unexpected refusal stays visible | M |
| **FR-32** | From outside, only the gateway shall be usable. Addresses for services shall not exist outside. An identity shall come only from a valid token. | a forged header must not be an identity | internal address: 404; forged token: no identity; service without key: 403 | M |
| **FR-33** | Functions for staff shall require the staff role, functions for customers a signed-in customer. | separation of duties | every such address with the wrong role: 401 or 403 | M |
| **FR-34** | Requests without a valid identity shall be limited per address. Signed-in customers shall not be limited. | guessing of passwords, misuse | the request above the limit: 429; recovery after the waiting time | S |
| **FR-35** | If a part of the system is not available, the answer shall say so, and other parts shall not wait for it longer than necessary. | G3 | 503 with a message; after three failures calls fail at once for two seconds; another instance is tried | M |
| **FR-36** | A request that changes something shall never be sent twice by the gateway on its own initiative. | two reports, two reservations | a connection that breaks in use: reading is repeated, changing is not | M |

### 5.9 Specified, but not implemented

| ID | Requirement | Rationale | Fit criterion | Pr. |
|---|---|---|---|---|
| **FR-37** | *(planned)* The app shall show the price of the running trip. | transparency | displayed price equals the later bill to the minute | S |
| **FR-38** | *(planned)* A customer shall receive a message when a bill was late, declined or corrected. | nobody likes surprises | message within one minute | S |
| **FR-39** | *(planned)* Staff shall be able to refund a trip partly or completely. | complaints | refund recorded with person and reason, at most the charged amount | M |
| **FR-40** | *(planned)* The licence shall be checked by a photo of the document and a video. | verification by staff does not scale | decision within five minutes | S |
| **FR-41** | *(planned)* A customer shall be able to obtain and erase personal data, as far as no legal retention applies. | [2] | export and erasure over all services within 30 days | M |
| **FR-42** | *(planned)* Cars shall report position and charge level by themselves. | trust in the map | a change is visible within ten seconds | M |
| **FR-43** | *(planned)* A customer shall be able to sign out on all devices. Every token issued before shall stop working. | a lost phone, RSK-09 | a token issued before the sign-out is refused within one minute (QR-20) | S |
| **FR-44** | *(planned)* Staff shall be able to open, for any trip, the trace of all calls and events that belong to it. | UC-08, G6 | search by trip number shows every service that took part, with times | S |

---

## 6. State models

### 6.1 Trip

```mermaid
stateDiagram-v2
  [*] --> STARTING: start requested
  STARTING --> ACTIVE: all four steps answered
  STARTING --> CANCELLING: a step was refused, or 8 s have passed
  CANCELLING --> CANCELLED: car and money are undone
  ACTIVE --> LOCKING: end requested, time recorded
  LOCKING --> ACTIVE: outside the service area
  LOCKING --> BILLING: car locked
  BILLING --> COMPLETED: charged
  BILLING --> UNPAID: charge declined
  CANCELLED --> [*]
  COMPLETED --> [*]
  UNPAID --> [*]
```

| State | Meaning for the customer | Car | Money | Who acts next |
|---|---|---|---|---|
| STARTING | "one moment" | reserved or in use | none or blocked | system, at most 8 s |
| ACTIVE | driving | in use | blocked | customer |
| LOCKING | "one moment" | in use or free | blocked | system |
| BILLING | trip is over | free | blocked or charged | system |
| COMPLETED | bill received | free | charged once | nobody |
| UNPAID | debt | free | not charged, not blocked | customer (UC-04) |
| CANCELLING | "one moment" | any | any | system |
| CANCELLED | trip did not happen | not in use by this trip | not charged, not blocked | nobody |

The states ACTIVE, COMPLETED, UNPAID and CANCELLED are states of rest. All others are left without any action of a
person.

### 6.2 Car

```mermaid
stateDiagram-v2
  [*] --> AVAILABLE: added by staff
  AVAILABLE --> RESERVED: reserve
  RESERVED --> AVAILABLE: release, or 15 minutes
  RESERVED --> IN_USE: unlocked for a trip
  IN_USE --> AVAILABLE: trip ended or undone
  IN_USE --> BLOCKED: trip ended, serious damage open
  AVAILABLE --> BLOCKED: serious damage
  RESERVED --> BLOCKED: serious damage
  BLOCKED --> AVAILABLE: last serious report closed
```

### 6.3 Payment of a trip

```mermaid
stateDiagram-v2
  [*] --> HELD: hold
  [*] --> RELEASED: cancelled before the hold arrived
  HELD --> RELEASED: trip cancelled
  HELD --> CAPTURED: charge approved
  HELD --> FAILED: charge declined
  FAILED --> PAID_LATER: debt paid
```

RELEASED without a preceding HELD is intended. It is the mark that makes a delayed hold harmless (FR-14).

### 6.4 Delivery of an event

```mermaid
stateDiagram-v2
  [*] --> STORED: written with the change, in one transaction
  STORED --> PUBLISHED: relay added it to the stream
  PUBLISHED --> DELIVERED: a consumer group received it
  DELIVERED --> ACKNOWLEDGED: effect and position stored, then acknowledged
  DELIVERED --> DELIVERED: consumer crashed, entry claimed again after 30 s
  ACKNOWLEDGED --> [*]
```

An event can be published twice (relay crashed after adding, before marking) and delivered twice (consumer crashed
after storing, before acknowledging). Neither has a second effect, because a reader stores the effect together with
the last number it has processed and skips every event up to that number (FR-07, FR-22).

---

## 7. Data

### 7.1 Data objects

| Object | Main attributes | Owner | Class | Retention *(planned)* |
|---|---|---|---|---|
| Account | e-mail, password hash, name, licence number, verified, number of debts | Accounts | personal | until erasure, licence 1 year after the last trip |
| Car | plate, model, position, charge, state, reservation, blocks | Fleet | reservation is personal | reservation: 15 minutes |
| Use of a car | trip, car, state | Fleet | pseudonymous | 30 days |
| Tariff | unlocking fee, per minute, daily maximum, valid from | Pricing | public | unlimited |
| Card | customer, token of the provider | Payments | confidential | until replaced |
| Payment | trip, state, hold, amount | Payments | personal, commercial | 10 years |
| Trip | customer, car, tariff, state, times, end position, price | Trips | personal, movement | position 90 days, rest 10 years |
| Damage report | car, reporter, severity, text, last driver | Damage | personal | until settled |
| Ride | trip, car, customer | Damage | personal | 1 year |
| Event in the outbox | number, type, data, time, trace, time of publishing | the publishing service, in its database | as its content | 30 days |
| Event in the stream | the same, as a stream entry | the publishing service, in Redis | as its content | 7 days |
| Position of a reader | stream, last number processed | the reading service | technical | as long as the reader exists |
| Position on the map | free cars with place and charge | Map, in Redis | public | none, rebuilt from events |
| Withdrawn token | token number or customer, time of withdrawal | Gateway, in Redis | pseudonymous | until the token would have expired |
| Trace | services, calls, times, trip number | Operations, in Jaeger | pseudonymous | 7 days |

### 7.2 Rules for data

1. Every object has exactly one owner. Only the owner reads and writes it directly.
2. Copies exist only where the table says so, and each copy names its source: Map copies from Fleet, Ride copies from
   Trips, the number of debts copies from Payments.
3. A copy may be late, but it shall become correct without manual work (FR-07, FR-22).
4. The name and the e-mail address exist only in Accounts. All other services know a meaningless identifier (CON-02).
   This also holds for events, traces, metrics and log lines (QR-13).
5. The start position of a trip is not stored, because no requirement needs it (CON-02).
6. Every service reaches only its own database. Its login role has no right to connect to another one (ADR-03).

### 7.3 Invariants at rest

These sentences are executable in `tests/world.py` and are checked by every fault experiment.

| # | Invariant |
|---|---|
| 1 | A completed trip has exactly one charge, and its amount is the price. |
| 2 | A cancelled or active trip has no charge. |
| 3 | Money is blocked only for active trips. |
| 4 | A car is in use if and only if an active trip has it. |
| 5 | A customer has at most one active trip. |
| 6 | No trip is in an intermediate state. |

### 7.4 Where data lives

```mermaid
flowchart LR
  subgraph PG[PostgreSQL server]
    DA[(accounts)]
    DF[(fleet)]
    DP[(pricing)]
    DY[(payments)]
    DT[(trips)]
    DD[(damage)]
  end
  subgraph RD[Redis]
    ST[[one stream per publisher]]
    GEO[(map: free cars)]
    LIM[(rate limits, withdrawn tokens)]
  end
  Accounts --> DA
  Fleet --> DF
  Pricing --> DP
  Payments --> DY
  Trips --> DT
  Damage --> DD
  Map --> GEO
  Gateway --> LIM
  DF & DY & DT & DD -. outbox, relay .-> ST
```

Each database contains the tables of its service, its outbox and the positions of its readers. Redis holds nothing that
cannot be rebuilt: streams are refilled from the outboxes, the map from the stream of Fleet, limits start again at zero.

---

## 8. Interfaces

### 8.1 Rules for all interfaces

JSON over HTTP. Money in cents, time in seconds since 1970, positions in degrees. Errors have the form
`{"error": "sentence for people"}` and a status: 400 invalid, 401 not signed in, 402 declined, 403 not allowed,
404 unknown, 409 not possible in this state, 415 not JSON, 422 outside the area, 429 too many, 503 not available.

Every service describes its addresses in OpenAPI 3.1 at `/openapi.json`. The description is produced from the code, so
it cannot differ from it. It is reachable only inside the internal network.

### 8.2 Public interface, through the gateway

| Method and address | Who | Purpose | Requirement |
|---|---|---|---|
| `POST /accounts` | everybody | register | FR-01 |
| `POST /accounts/login` | everybody | obtain a token | FR-02 |
| `POST /accounts/logout-everywhere` | customer | withdraw all tokens *(planned)* | FR-43 |
| `GET /accounts/me` | customer | own data and number of debts | FR-04 |
| `POST /accounts/{id}/verify` | staff | verify a licence | FR-03 |
| `GET /map?lat&lon` | everybody | free cars nearby | FR-05 |
| `POST /cars/{id}/reserve` | customer | reserve | FR-08 |
| `POST /cars/{id}/release` | customer | release | FR-11 |
| `POST /cars`, `GET /cars`, `POST /cars/{id}/offline` | staff | manage cars | FR-30 |
| `POST /trips` | customer | start, or obtain the running trip | FR-13, FR-15 |
| `POST /trips/{id}/end` | customer | end | FR-18 |
| `GET /trips`, `GET /trips/{id}` | customer | own trips | FR-18 |
| `GET /unfinished-trips` | staff | what the system still works on | FR-31 |
| `POST /tariffs` | staff | add a tariff | FR-24 |
| `GET /tariffs/current` | everybody | valid tariff | FR-24 |
| `POST /cards` | customer | store a token | CON-01 |
| `GET /debts`, `POST /debts/{trip}/pay` | customer | see and pay debts | FR-23 |
| `POST /damage-reports` | customer | report | FR-26 |
| `GET /damage-reports`, `POST /damage-reports/{id}/close` | staff | work on reports | FR-28 |

### 8.3 Internal interface

Not reachable from outside (FR-32). Every step may be repeated any number of times with the same effect.

| Provider | Address | Caller | Meaning | Undone by |
|---|---|---|---|---|
| Accounts | `GET /internal/accounts/{id}/may-drive` | Trips | check BR-01 | not necessary |
| Accounts | `GET /internal/keys` | Gateway | public keys for verifying tokens | not necessary |
| Pricing | `GET /internal/tariffs/current` | Trips | tariff at the start | not necessary |
| Pricing | `POST /internal/quotes` | Trips | price of a duration | not necessary |
| Payments | `POST /internal/payments/{trip}/hold` | Trips | block money | `release` |
| Payments | `POST /internal/payments/{trip}/release` | Trips | give it back, leave a mark | none |
| Payments | `POST /internal/payments/{trip}/capture` | Trips | charge once | none (BR-11) |
| Fleet | `POST /internal/cars/{id}/take` | Trips | unlock | `untake` |
| Fleet | `POST /internal/cars/{id}/untake` | Trips | lock, leave a mark | none |
| Fleet | `POST /internal/cars/{id}/give-back` | Trips | check the area, lock | none |

| Event | Publisher | Stream | Reader | Effect |
|---|---|---|---|---|
| CarChanged | Fleet | `fleet.events` | Map | position and state on the map |
| TripStarted, TripEnded | Trips | `trips.events` | Damage | last driver |
| TripPaid, TripUnpaid | Trips | `trips.events` | none yet (FR-38) | |
| CaptureFailed, DebtPaid | Payments | `payments.events` | Accounts | number of debts plus or minus one |
| SeriousDamage, DamageRepaired | Damage | `damage.events` | Fleet | car out of service or back |

Every event has the same envelope: the publishing service, its number in the outbox of that service, the type, the time,
the trace context [4] and the data. The number orders the events of one publisher and lets a reader skip events it has
already processed.

### 8.4 Neighbouring systems

| System | Expected behaviour | Simulation in this project |
|---|---|---|
| **Payment provider** | hold, charge, void, each with a key; a repeated key is not carried out again (ASM-04); a void without a hold is not recorded | `kerb/bank.py`, with its own records. Tokens: `tok_ok`, `tok_declined` (no hold), `tok_broke` (hold, but no charge) |
| **Car** | lock, unlock, lock state; may be unreachable (ASM-05) | a field *offline* in Fleet |

### 8.5 User interface

Two pages without a framework: the app for customers (map, reservation, running trip, bill, debt, damage) and the page
for operations (cars, unfinished trips, damage reports). Both shall work in a current browser without installation.

### 8.6 Interfaces for operation

| Address or channel | Offered by | Used by | Purpose |
|---|---|---|---|
| `GET /health/live` | every service | Docker | the process runs; restarted if not |
| `GET /health/ready` | every service | Docker, gateway | database and Redis reachable, replay finished; no traffic before |
| `GET /metrics` | every service | Prometheus | request rate, errors, duration, state of every circuit breaker, age of the oldest unsent outbox row, entries waiting in each consumer group, number of unfinished trips |
| OTLP | every service | OpenTelemetry Collector | traces and log lines with the trace number |
| HTTP header `traceparent` | every call | the next service | continues the trace of the request [4] |

---

## 9. Quality requirements

Each requirement is a scenario with a number. The last column shows what was measured on a prototype of the system
(Windows 11, 8 threads, Python 3.14, all processes on one machine, standard library only, SQLite with a synchronous
write for every commit). Payment provider and car are simulated without delay, so their real response times come on
top. Every value shall be measured again in the environment of section 2.7 (ADR.md, order of implementation, step 7).

| ID | Quality | Scenario | Required | Measured on the prototype [3] |
|---|---|---|---|---|
| **QR-01** | Consistency | At every remote call of a trip, a request is lost, arrives much too late, its answer is lost, or the caller crashes before or after it. Alone and in pairs, continued at once or much too late. | no violated invariant (7.3) | 1,870 scenarios, 0 violations |
| **QR-02** | Recoverability | Trips, Payments and Fleet are killed at random moments while 12 customers start and end trips. | no violated invariant, at rest within 10 s | 45 kills, 2,922 trips, 0 violations, 0.2 s |
| **QR-03** | Fault isolation | Any service except Trips and Fleet is down. | a trip can be ended | yes, for all five |
| **QR-04** | Response time | A customer starts a trip. | 95 % below 1 s | 11.4 ms (median 9.5 ms) |
| **QR-05** | Response time | A customer ends a trip. | 95 % below 0.5 s | 7.2 ms (median 5.7 ms) |
| **QR-06** | Freshness | A car is reserved. It disappears from the map. | 95 % within 1 s | 213 ms (median 185 ms) |
| **QR-07** | Capacity, map | Views of the map per second in the peak of section 10, tenfold. | 207 per second | 2,023 per second with two instances |
| **QR-08** | Capacity, trips | Complete trips per second in the peak of section 10, tenfold. | 7 per second | 155 per second with 16 customers |
| **QR-09** | Fault isolation | Payments accepts connections and never answers, and 12 bills are waiting. The trip of an uninvolved customer has to be continued. | within 5 s | 1.3 s (35.5 s without circuit breaker) |
| **QR-10** | Independence | Many people look at the map at full load. Others reserve cars. | reservation at most 1.5 times slower | 2.4 ms instead of 2.0 ms (6.0 ms if Fleet answered the map itself) |
| **QR-11** | Security | Payment cards are known to one service only. | no other service contains or stores a token | automatic check F12 |
| **QR-12** | Security | Somebody outside calls an internal address, or sends identity headers directly. | 404 or no identity | automatic checks F09, FR-32 |
| **QR-13** | Privacy | Name and e-mail address leave Accounts. | never, also not in events, traces, metrics or log lines | no event and no internal answer contains them |
| **QR-14** | Modifiability | A service is rewritten by another team. | no other service is touched, the service has fewer than 250 lines | automatic checks F01, F02, F03 |
| **QR-15** | Testability | All services run in one process, and a fault can be placed at any call. | complete suite below 60 s | 15 s |
| **QR-16** | Recoverability | The read model of the map starts empty and 100,000 events have to be applied. | complete within 30 s | 5.3 s |
| **QR-17** | Operability | A trip is stuck. | state, attempts and reason visible without reading log files | FR-31 |
| **QR-18** | Observability | A trip is slow or stuck. Operations want to know which service it waits for. | the trace of the trip is found by its number within one minute and shows every call and event | not yet measured |
| **QR-19** | Deployability | A developer starts the whole system on a new computer with Docker. | one command, ready within 2 minutes after the images are built, no manual step | not yet measured |
| **QR-20** | Security | A customer signs out on all devices, and a stolen token is used afterwards. | refused within one minute | not yet measured |
| **QR-21** | Recoverability, events | Redis is restarted, a relay crashes after publishing, and a reader crashes after storing an effect, while 12 customers start and end trips. | no event lost, none effective twice, all readers up to date within 10 s after Redis is back | not yet measured |

**Order of importance.** If two qualities conflict, the earlier one wins: QR-01, QR-03, QR-11, QR-09, QR-06, QR-04. The
order is used in [ADR.md](ADR.md), for example where availability at the end of a trip is preferred to immediate billing.

---

## 10. Load

The public statistics give the size of the fleet, not its use. The second and third line are therefore assumptions and
are marked as such.

| Step | Calculation | Result |
|---|---|---|
| Cars of an average free-floating provider | 24,800 cars / 6 providers [1] | 4,133 cars |
| Trips per day | 4,133 × 5 (ASM-02) | 20,667 trips |
| Busiest hour | 20,667 × 12 % (ASM-02) | 2,480 trips per hour |
| Peak | 2,480 / 3,600 s | 0.69 trips per second |
| **Required, tenfold reserve** | 0.69 × 10 | **7 trips per second** |
| Views of the map at the peak | 0.69 × 30 (ASM-03) | 20.7 per second |
| **Required, tenfold reserve** | 20.7 × 10 | **207 views per second** |
| Data per year | 20,667 × 365 trips × about 1 kB over all services | about 7.5 GB |
| Events per day (estimate) | 20,667 trips × about 10 events | about 207,000 |
| Streams in Redis, 7 days | 207,000 × 7 × about 0.5 kB | about 0.7 GB |
| Map in Redis | 4,133 cars × about 0.2 kB | below 1 MB |

**Consequence.** The load is small for one city and even for an average provider. It does not justify a distributed
system. What justifies it are the goals G2 to G5 together with ASM-01. This is stated here on purpose, because the
opposite is often claimed. One PostgreSQL server and one Redis instance carry this load with a wide margin.

---

## 11. Risks and open points

### 11.1 Risks

| ID | Risk | Probability | Damage | Measure |
|---|---|---|---|---|
| **RSK-01** | ASM-01 is wrong: one team runs seven services and spends its time on operation. | medium | high | Boundaries are kept clean, so that services can be joined into one process. The test environment already does this. |
| **RSK-02** | Fleet fails. Reserving, starting and ending are impossible. | low | high | Restarted by Docker within seconds, the end is recorded and repeated. With PostgreSQL, a second instance of Fleet can run (ADR-03). |
| **RSK-03** | Trips fails while people drive. They cannot end their trips. | low | high | As RSK-02. The recorded state allows a replacement to continue at once. |
| **RSK-04** | The payment provider carries out an operation twice in spite of the key. | low | high | Daily comparison of both records *(planned)*. |
| **RSK-05** | After a long outage of Payments, many bills wait. | medium | medium | Several workers share the waiting trips with `SKIP LOCKED` (ADR-05). On the prototype, one loop needed 5.9 s for 960 waiting bills. |
| **RSK-06** | Events pile up, and rebuilding the map takes longer over time. | medium | low | Outbox rows are deleted after 30 days, streams keep 7 days, and the map does not replay at every start (ADR-07, ADR-08). |
| **RSK-07** | A customer starts a second trip while the first one is still being billed, and has no money. | low | low | Accepted: BR-05 limits the loss, and the debt closes the account afterwards. |
| **RSK-08** | The shared key between gateway and services is stolen. | low | high | Services have no published ports (ADR-14). Certificates per service *(planned, ADR-09)*. |
| **RSK-09** | An identity token is stolen. It is valid until it expires. | medium | medium | Tokens are valid 15 minutes and can be withdrawn (FR-43, ADR-09). |
| **RSK-10** | Redis fails. Events, the map and the rate limit depend on it. | low | medium | Events wait in the outboxes and nothing is lost. Ending a trip does not need Redis (G2). Redis with persistence, and a replica *(planned)*. |
| **RSK-11** | More parts to run: a developer without Docker cannot start the system. | medium | low | The in-process test level needs neither Docker nor a database server (ADR-16). |
| **RSK-12** | Moving to the new infrastructure changes behaviour unnoticed. | medium | high | Services move one at a time. After each step, the same tests, planted faults and invariants run (ADR.md, order of implementation). |

### 11.2 Open points

| # | Question | Needed before | Responsible |
|---|---|---|---|
| 1 | Which payment provider, how long does it remember keys, and does it record a release without a hold? | operation | trips and money |
| 2 | May the end of a trip be accepted if the car does not confirm the lock? | operation | fleet, legal |
| 3 | How long may the end position of a trip be stored? | operation | data protection |
| 4 | Does the 50 EUR hold discourage customers with debit cards? | pricing decision | product |
| 5 | Are PostgreSQL and Redis operated by the team or bought as managed services? | operation | operations |

---

## 12. Traceability

The column *Checks* names test classes in `tests/test_services.py`. The test suite fails if an implemented requirement
has no test (check F16).

| Requirement | Use case | Rules | Goal | Decision | Checks |
|---|---|---|---|---|---|
| FR-01, FR-02 | UC-06 | CON-02 | G4 | ADR-02, ADR-09 | Accounts |
| FR-03 | UC-02, UC-06 | BR-01 | G1 | ADR-04 | Accounts |
| FR-04 | UC-02, UC-04 | BR-01 | G1 | ADR-07 | End |
| FR-05, FR-06 | UC-01 | BR-04 | G3 | ADR-08 | Map |
| FR-07 | UC-01 | BR-04 | G3 | ADR-07, ADR-08 | Map, Events |
| FR-08, FR-09, FR-10, FR-11, FR-12 | UC-01 | BR-02, BR-03, BR-04 | G1 | ADR-02, ADR-03 | Reservation |
| FR-13 | UC-02 | BR-01, BR-05 | G1 | ADR-04 | Start |
| FR-14 | UC-02 | CON-03 | G1 | ADR-05 | Start |
| FR-15 | UC-02 | BR-03 | G1 | ADR-05 | Start |
| FR-16 | UC-02 | CON-03 | G1, G3 | ADR-04, ADR-10 | Start |
| FR-17 | UC-02, UC-03 | CON-03 | G1 | ADR-04, ADR-05 | Saga, Start, Calls |
| FR-18 | UC-03 | BR-06 | G2 | ADR-06 | End |
| FR-19 | UC-03 | BR-09 | G2 | ADR-06 | End |
| FR-20 | UC-03, UC-07 | BR-08 | G1 | ADR-02 | End |
| FR-21 | UC-03 | BR-10 | G1 | ADR-05, ADR-11 | End |
| FR-22 | UC-04 | BR-11 | G1 | ADR-07, ADR-11 | End, Events |
| FR-23 | UC-04 | BR-01, BR-11 | G2 | ADR-07, ADR-11 | End |
| FR-24, FR-25 | UC-07 | BR-07, BR-08, CON-04 | G5 | ADR-02, ADR-13 | Pricing |
| FR-26, FR-29 | UC-05 | | G3 | ADR-07 | Damage |
| FR-27, FR-28 | UC-05 | BR-04, BR-12 | G3 | ADR-07 | Damage |
| FR-30 | | BR-04 | | ADR-02 | Operations |
| FR-31 | UC-08 | | G1 | ADR-04, ADR-05 | Operations, Start |
| FR-32, FR-33 | all | CON-02 | G4 | ADR-09 | Access, Gateway |
| FR-34 | UC-06 | | G3 | ADR-09 | Access, Gateway |
| FR-35 | all | | G3 | ADR-10 | Calls, Gateway |
| FR-36 | all | | G1 | ADR-10 | Repetition, Gateway |
| FR-37, FR-38, FR-39, FR-40, FR-41, FR-42 | UC-03, UC-06 | CON-02 | | open | planned |
| FR-43 | UC-06 | | G4 | ADR-09 | planned |
| FR-44 | UC-08 | CON-02 | G6 | ADR-15 | planned |
| QR-01, QR-02 | UC-02, UC-03 | CON-03, BR-10 | G1 | ADR-04, ADR-05 | Saga, `bench.py` e1, e2 |
| QR-03 | UC-03 | | G2, G3 | ADR-01, ADR-06 | `bench.py` e3 |
| QR-04, QR-05 | UC-02, UC-03 | | | ADR-01, ADR-10 | `bench.py` e4 |
| QR-06, QR-07, QR-10, QR-16 | UC-01 | | G3 | ADR-07, ADR-08 | `bench.py` e5 |
| QR-08 | UC-02, UC-03 | | | ADR-03 | `bench.py` e7 |
| QR-09 | UC-02, UC-03 | | G3 | ADR-10 | `bench.py` e6 |
| QR-11, QR-12, QR-13 | | CON-01, CON-02 | G4 | ADR-09, ADR-11, ADR-15 | F09, F12, Access, Gateway |
| QR-14 | | | G5 | ADR-01, ADR-02, ADR-12 | F01, F02, F03, F13 |
| QR-15 | | | G5 | ADR-12, ADR-16 | `tests/world.py` |
| QR-17 | UC-08 | | G1, G6 | ADR-04, ADR-15 | Operations |
| QR-18 | UC-08 | CON-02 | G6 | ADR-15 | planned |
| QR-19 | | CON-05 | G5 | ADR-14 | planned |
| QR-20 | UC-06 | | G4 | ADR-09 | planned |
| QR-21 | UC-02, UC-03 | | G1 | ADR-07 | planned |

---

## 13. Verification and acceptance

| Method | What it proves | Command |
|---|---|---|
| **Behaviour tests** with simulated network | every implemented functional requirement | `pytest`, or `python -m unittest discover -s tests` |
| **Fault injection** at each call and each state change | FR-17, QR-01 | contained in the tests, extended to pairs by `python bench.py e1` |
| **Architecture checks** F01 to F19 | decisions, form and wording of the documents | contained in the tests |
| **Planted faults** | that the tests notice mistakes | `python tests/planted_faults.py` |
| **Integration tests** against real PostgreSQL and Redis *(planned)* | locks, streams and migrations behave as on the simulated level | `pytest -m integration`, containers started by Testcontainers |
| **Measurements** with real processes | the numbers in section 9 | `python bench.py` |
| **Demonstration** | the use cases, for people | `docker compose up`, or `python demo.py` without containers |

**Acceptance.** The system is accepted if (1) all tests pass, (2) every planted fault is detected, (3) every value in
section 9 fulfils its requirement, and (4) the demonstration completes with the last line
`open sagas: 0 | money still blocked: 0`.

**What this does not prove.** Nothing has been tested with a real payment provider, a real car, a real network between
computers, or real customers. Encryption of the traffic and backups are not implemented. Monitoring is specified but not yet
built.
