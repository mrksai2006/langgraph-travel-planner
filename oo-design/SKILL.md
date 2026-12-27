---
name: oo-design
description: Write modular, production-ready code by applying SOLID principles and GoF design patterns (distilled from oodesign.com). Use whenever starting a new project, adding a feature, module, or service, designing classes/interfaces/APIs, refactoring tangled or hard-to-test code, or reviewing code for coupling, extensibility, or maintainability — even if the user never says "SOLID" or "design pattern".
---

# OO Design — modular, production-ready code

Source material: https://www.oodesign.com/ (SOLID principles + creational, structural, behavioral patterns). The production-readiness checklist below is general engineering practice, not from that site.

## Core stance

1. **Principles are guidelines, not laws.** oodesign repeatedly says a principle is "only a principle": every abstraction costs extra classes, indirection, and effort. Add flexibility **where change is expected or already happening**; keep everything else simple and direct.
2. **No pattern without a forcing problem.** Before introducing a pattern, name the concrete smell or requirement it solves (use the table below). If you can't name it, don't add it.
3. **Existing code wins over textbook form.** In an existing codebase, match its structure, naming, and idioms. Introduce a pattern in the house style, not as a Java-style transplant.
4. **Adapt to the language.** The patterns were written for Java/C#. In languages with first-class functions, a Strategy, Command, or hook can be a plain function; a module-level instance can replace a Singleton; built-in iterators/generators replace a hand-rolled Iterator. oodesign notes some patterns are unnecessary in functional languages. Keep the *intent*, drop ceremony.

## Workflow

Follow these steps for any non-trivial code (a new project, feature, or module):

1. **Find the axes of change.** Before coding, list: the distinct responsibilities; what is likely to vary (new types, providers, formats, rules, channels); and the external boundaries (database, HTTP, third-party SDKs, filesystem, clock, queue).
2. **Sketch modules.** One responsibility per class/module. Business logic sits in the middle and depends only on abstractions it owns; I/O and third-party code sit at the edges behind those abstractions. Group files by feature/module, and keep each module's public surface small.
3. **Run the SOLID check** (table below). For details and examples, read [references/solid.md](references/solid.md).
4. **Reach for a pattern only via the smell table.** When you apply one, read its entry in the matching reference file: the "hot points" there are what make the implementation safe in production.
5. **Implement to the production-readiness checklist.**
6. **Self-review with the review checklist** before calling the work done.

For non-trivial work, state the design briefly (modules, key abstractions, any pattern used and *why*) before or alongside the code. A few lines is enough.

## SOLID quick check

| Principle | Ask | Violation signal | Typical fix |
|---|---|---|---|
| **S**ingle Responsibility | Can I name exactly one reason this class would change? | Class mixes storage, validation, formatting, notification, or auth; editing one concern risks breaking another | Split per responsibility; put the varying part behind an abstraction |
| **O**pen/Closed | Can I add the next variant without editing tested code? | `if/switch` on a type code that grows with every new variant | Polymorphism: move type-specific behavior into the types; central code calls the abstraction |
| **L**iskov Substitution | Does every subtype honor the base type's contract? | A subtype overrides behavior callers rely on (Square/Rectangle); `instanceof` checks before calls | Don't inherit; compose or introduce a separate abstraction |
| **I**nterface Segregation | Does each implementer use every method it's given? | Empty, dummy, or `throw NotImplemented` method bodies; clients that use a small slice of a big interface | Split the interface by the clients that use it (Adapter to migrate a fat interface gradually) |
| **D**ependency Inversion | Does high-level logic depend on concrete low-level classes? | `new Database()` / `new HttpClient()` inside business logic; tests need real infrastructure | Depend on an interface; inject via constructor (prefer), method, or property; wire in one composition root |

## Smell → pattern

| You see / need | Consider | Reference |
|---|---|---|
| Creation picked by a type key or string; new types keep being added | **Factory** with registration (map of key → creator), not a growing switch | creational |
| A base class knows *when* to create something but subclasses decide *what* | **Factory Method** | creational |
| Families of objects that must be used together (per region, theme, vendor) | **Abstract Factory** | creational |
| Constructor with many optional parts, or multi-step assembly of a complex object | **Builder** | creational |
| Object creation is expensive and you need copies with small variations | **Prototype** | creational |
| An expensive shared resource (connections, remote handles) | **Object Pool**; prefer the platform/library pool | creational |
| Exactly one instance is genuinely required | **Singleton**, ideally one instance *injected*, not a global lookup | creational |
| A third-party or legacy API doesn't match the interface your code wants | **Adapter** (also: wrap every third-party SDK you depend on) | structural |
| Two independent dimensions of variation causing a subclass explosion (abstraction × platform) | **Bridge** | structural |
| Part-whole trees where leaves and groups should be treated the same | **Composite** | structural |
| Add cross-cutting behavior (caching, retry, logging, metrics) to an object without subclass explosion | **Decorator** | structural |
| Lazy loading, access control, remote access, or reference counting behind the same interface | **Proxy** | structural |
| A huge number of similar objects is exhausting memory | **Flyweight** | structural |
| A request should pass through a pipeline of handlers (middleware, approvals, filters) | **Chain of Responsibility** | behavioral |
| Operations to queue, schedule, retry, log, undo, or batch into macros | **Command** (+ **Memento** for undo state) | behavioral |
| Several parts must react when one object's state changes | **Observer** | behavioral |
| Many components talking to each other many-to-many | **Mediator** | behavioral |
| Interchangeable algorithms or policies chosen at runtime | **Strategy** | behavioral |
| An algorithm with a fixed skeleton and steps that vary | **Template Method** (inheritance) or Strategy (composition) | behavioral |
| Many unrelated operations over a stable set of heterogeneous types (AST, report over a domain tree) | **Visitor** | behavioral |
| Repeated `if (x != null)` checks for an optional collaborator (logger, notifier) | **Null Object** | behavioral |
| Snapshot and restore or roll back state without exposing internals | **Memento** | behavioral |
| A tiny rule language or expression format | **Interpreter**; use a real parser library for anything formal | behavioral |
| Traverse a custom collection without exposing its internals | **Iterator**, via the language's iteration protocol | behavioral |

References: [creational](references/creational-patterns.md) · [structural](references/structural-patterns.md) · [behavioral](references/behavioral-patterns.md)

## Over-engineering guardrails

- **Abstract at boundaries and real variation points only.** An interface for I/O (DB, HTTP, clock, filesystem) pays for itself in testability. An interface over a pure helper with one implementation usually doesn't. oodesign on DIP: if a class is unlikely to change, the principle is not needed.
- **Don't add a factory by default.** It's worth it only with many objects of a shared base type that you handle as abstractions.
- **Don't over-split interfaces.** Aggressive ISP gives you a swarm of single-method interfaces that are hard to navigate.
- **Watch growing hubs.** A Mediator, Factory, or "Manager" that keeps gaining responsibilities is a new SRP violation. Split it.
- **Code that repeatedly checks concrete types and casts** means the abstraction is wrong. Fix the design instead of adding more checks.
- **Prefer composition over inheritance** unless the subtype is truly substitutable (LSP) and the hierarchy is shallow.

## Production-readiness checklist (general practice, beyond oodesign)

- **Errors:** validate inputs at the boundaries; fail fast with specific, actionable errors; never swallow exceptions silently. Every external call gets a timeout, and retries apply only to idempotent operations.
- **Configuration:** no hard-coded secrets, URLs, or environment-specific values. Inject config; load secrets from the environment or a secret manager.
- **Dependency wiring:** construct the object graph in one composition root (main, app factory, DI container). Business classes don't call `new` on infrastructure.
- **Concurrency and resources:** shared mutable state (Singletons, pools, flyweights, caches) must be thread/async-safe. Release what you acquire (`finally`, `with`, `using`, `defer`).
- **Immutability:** value objects and DTOs are immutable by default. Expose the minimum public API.
- **Observability:** structured logs at module boundaries, carrying correlation IDs where relevant. Never log secrets or PII.
- **Testing:** unit-test business logic with fakes injected through the abstractions above. Every new Strategy, handler, or visitor gets its own tests. Add integration tests at the real boundaries.
- **Docs:** a README that says how to run, test, and configure. Note non-obvious design decisions (for example, which operations trigger notifications).

## Review checklist (run before declaring done)

- [ ] Each class/module has one nameable reason to change.
- [ ] Adding the most likely next variant means adding a file and registering it, not editing a switch in tested code.
- [ ] No business logic depends directly on a concrete I/O or third-party class.
- [ ] No empty, dummy, or throwing interface implementations; no subtype that breaks its parent's contract.
- [ ] Every pattern used has a named forcing problem. Remove any that don't.
- [ ] Each pattern's hot points (see references) are handled: e.g. a Chain can't silently drop a request, Observer notifies only after state is consistent, a Pool release is guaranteed.
- [ ] Production checklist items are addressed; tests exist and pass.
