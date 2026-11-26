# Kerb

Free-floating car sharing, built as **microservices**. Course project for Advanced Software Architecture.

| Read | What it is |
|---|---|
| `Project_Explained.pdf` | idea, pattern, pros and cons, bottlenecks and solutions |
| `Presentation.pdf` | the talk |
| [SRS.md](SRS.md) | what the system must do, and how well |
| [ADR.md](ADR.md) | twelve architecture decisions with their alternatives |

## Running it

Python 3.12 or newer (developed on 3.14). Nothing to install.

```
python demo.py                          # starts nine processes and plays six scenes
                                        # app :8080, operations :8080/staff
python -m unittest discover -s tests    # 105 tests, about 15 seconds
python bench.py                         # seven experiments, about 8 minutes
python tests/planted_faults.py          # plants 93 faults and checks that the tests notice, about 5 minutes
python docs/build.py                    # builds both PDFs, needs Chrome or Edge and pdftotext
```

## Layout

```
kerb/services/     Accounts, Fleet, Pricing, Payments, Trips, Damage, Map
                   one file and one database each (Map: memory only)
kerb/kit/          web, db, rpc, events, token: the technical parts all services share
kerb/gateway.py    the only door from outside
kerb/launcher.py   starts every service as its own process
kerb/bank.py       simulated payment provider
kerb/pages/        app for customers, page for operations
tests/             behaviour with fault injection, and the decisions of ADR.md as automatic checks
docs/              sources of the two PDFs
```

**A starting point for reading:** `advance()` in `kerb/services/trips.py`, then `tests/world.py`.

**Not for operation.** The payment provider and the cars are simulated, and traffic between the services is not encrypted.
