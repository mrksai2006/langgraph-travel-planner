# SOLID principles

Source: https://www.oodesign.com/design-principles

SOLID principles help avoid three properties of bad design (Robert Martin):
- **Rigidity:** a change ripples through many parts of the system.
- **Fragility:** a change breaks unrelated parts.
- **Immobility:** code can't be reused outside its original application.

Sketches below use TypeScript-like pseudocode. Translate to the project's language and idioms.

---

## Single Responsibility Principle (SRP)

Source: https://www.oodesign.com/single-responsibility-principle

**Statement:** A class should have only one reason to change. A responsibility *is* a reason to change; if a class has two, split it into two classes.

**Why:** A class with several responsibilities is fragile, because changing one can affect the others. With one responsibility per class, a future change lands in exactly the class that owns it, and team members can work on different parts in parallel.

**Violation signs**
- The class grew to handle several concerns: storage, validation, reporting, notifications, auth.
- You can name more than one reason it might change.
- A change for one concern could break another in the same class.

**Examples from oodesign**
- `Email` mixing protocol serialization (POP3/IMAP) with content format (plain text, HTML). Fix: extract a `Content` abstraction. A new protocol then changes only `Email`; a new content type changes only `Content`.
- `User` doing data + validation + reports + authentication + authorization → `User`, `UserValidator`, `UserReportGenerator`, `Authenticator`, `Authorizer`.
- `Order` also serializing, notifying, logging → `Order`, `PaymentProcessor`, `OrderSerializer`, `NotificationService`, `OrderLogger`.

**How to apply:** identify the distinct reasons to change, move each into its own class, and put an abstraction where a responsibility may vary.

**Caveat:** SRP is simple to state but hard to apply well. A good split requires understanding how the whole application will evolve, so treat it as a judgment call, not a mechanical rule.

---

## Open/Closed Principle (OCP)

Source: https://www.oodesign.com/open-closed-principle

**Statement:** Software entities (classes, modules, functions) should be open for extension but closed for modification. Add new behavior by adding code, with minimal changes to existing, tested code.

**Why:** Existing code is already tested; editing it risks breaking working features and forces retesting.

**Violation signs**
- Adding a new type requires editing a central class that others depend on.
- Behavior is selected by type codes or conditional chains that grow with each variant.

**Example**
```ts
// Violates OCP: every new shape edits the editor
drawShape(s: Shape) {
  if (s.type === 1) this.drawRectangle(s);
  else if (s.type === 2) this.drawCircle(s);
}

// Conforms: new shapes need no editor change
interface Shape { draw(): void }
class Circle implements Shape { draw() { /* ... */ } }
drawShape(s: Shape) { s.draw(); }
```

**How to apply:** move type-specific behavior into the type behind an abstract method or interface, and have the central class delegate to it. Patterns that help: Strategy, Template Method, Decorator, Factory Method, Observer.

**Caveat:** OCP is "only a principle". Flexible designs cost time, effort, and an extra level of abstraction. Apply OCP selectively to the areas most likely to change.

---

## Liskov Substitution Principle (LSP)

Source: https://www.oodesign.com/liskov-s-substitution-principle

**Statement:** Derived types must be completely substitutable for their base types. Code using a base-class reference must work unchanged with any derived class.

**Why:** When a subclass replaces rather than extends base behavior, existing modules that use it produce undesired effects.

**Classic violation:** `Square extends Rectangle` and overrides `setWidth`/`setHeight` to keep the sides equal. A caller holding a `Rectangle` sets width 5 and height 10 and expects area 50, but gets 100.

**Violation signs**
- Overrides that change behavior callers rely on, tighten preconditions, or weaken guarantees.
- Overrides that throw "not supported".
- Callers checking `instanceof` before using a base-typed reference.

**How to apply:** a subclass may extend the base behavior but must not change it. If an "is-a" relationship doesn't hold behaviorally, don't use inheritance: use composition or a separate abstraction (for example, `Shape` with independent `Rectangle` and `Square`). LSP is effectively an extension of OCP.

---

## Interface Segregation Principle (ISP)

Source: https://www.oodesign.com/interface-segregation-principle

**Statement:** Clients should not be forced to depend on interfaces they don't use. Prefer several small, client-focused interfaces over one "fat" or "polluted" interface.

**Example:** `IWorker { work(); eat(); }` forces `Robot` to implement `eat()`. A dummy implementation can corrupt behavior, such as reports counting more lunches than there are people. Fix: split into `IWorkable { work() }` and `IFeedable { eat() }`; `Robot` implements only `IWorkable`. A new capability gets its own interface (`IRechargeable`).

**Violation signs**
- Implementers contain empty, dummy, or throwing methods.
- One interface mixes methods that serve different clients.
- Clients use only a small slice of an interface they depend on.

**How to apply:** group the methods of a fat interface by the clients that use them, then split along those groups. To migrate an existing fat interface you can't change easily, use an **Adapter**.

**Relation to the other principles:** ISP is SRP for interfaces. Small interfaces make OCP extension easier, make it easier for subtypes to honor LSP contracts, and make good DIP abstractions.

**Caveat:** applied too aggressively, ISP produces many single-method interfaces that are hard to navigate. Focus on areas likely to be extended.

---

## Dependency Inversion Principle (DIP)

Source: https://www.oodesign.com/dependency-inversion-principle

**Statement:**
- High-level modules should not depend on low-level modules. Both should depend on abstractions.
- Abstractions should not depend on details. Details should depend on abstractions.

**Why:** Building high-level logic directly on low-level classes is rigid. A `Copy` module wired to `KeyboardReader` and `PrinterWriter` must be edited to write to a file, and it's hard to test. Put an abstraction layer between the two levels.

**Example**
```ts
// Violates DIP
class Manager { private worker = new Worker(); }

// Applies DIP: Manager owns the abstraction, details implement it
interface IWorker { work(): void }
class Worker implements IWorker { work() { /* ... */ } }
class SuperWorker implements IWorker { work() { /* ... */ } }
class Manager { constructor(private readonly worker: IWorker) {} }
```
Adding `SuperWorker` now requires no change to `Manager`.

**Injection styles**
- **Constructor injection:** the default choice. Dependencies are explicit and the object is valid from construction.
- **Method injection:** the dependency is passed to the one method that needs it (less common).
- **Property/setter injection:** allows lazy initialization and simpler constructors, which is useful when a factory builds the object.

**How to apply**
1. Identify the abstraction the high-level class needs, and define it from the high-level side.
2. Have low-level classes implement it.
3. Inject the implementation; don't `new` low-level objects inside high-level classes. Use a composition root, Factory / Abstract Factory / Prototype, or an IoC container (e.g., Spring, Angular DI).
4. In tests, inject fakes or mocks through the same abstraction.

**Caveat:** DIP adds classes, interfaces, and complexity. Don't apply it blindly: if a class is unlikely to change (and isn't an I/O boundary you need to fake in tests), skip it. Template Method is a classic example of DIP.
