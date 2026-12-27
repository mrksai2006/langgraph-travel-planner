# Structural patterns

Source: https://www.oodesign.com/structural-patterns/

Structural patterns compose classes and objects into larger structures while keeping them flexible and decoupled.

## Contents
- Adapter
- Bridge
- Composite
- Decorator
- Flyweight
- Proxy

---

## Adapter

Source: https://www.oodesign.com/adapter-pattern

**Intent:** Convert the interface of a class into another interface clients expect, so classes with incompatible interfaces can work together.

**Use when**
- Existing code (a library, legacy module, or vendor SDK) does what you need but has the wrong interface, and you can't or shouldn't change it.
- **Wrapping third-party libraries and frameworks.** Define the interface *your* code wants, then write an adapter per vendor. Switching vendors becomes a new adapter, not a rewrite. Do this by default for anything external you depend on.
- Migrating clients off a fat interface gradually (ISP).

**Structure:** Target (the interface the client wants); Adaptee (the existing class); Adapter (implements Target, delegates to Adaptee); Client.

**Variants**
- **Object adapter (composition), the default:** holds an Adaptee and forwards calls. Works with Adaptee subclasses, but every needed call must be delegated by hand.
- **Class adapter (inheritance):** subclasses both sides, which needs multiple inheritance or a Target that is an interface. No delegation code, but it's tied to one concrete Adaptee.
- **Two-way / n-way adapter:** implements both interfaces, so one object works in both systems.

**Hot points**
- Keep the adapter as thin as the gap requires. If the interfaces are similar, it just delegates; if they differ, it converts data or fills in missing operations. No business logic.
- Translate vendor errors and types into your own domain types at the adapter, so vendor details don't leak inward.

**Related:** Strategy (adapters implementing the same Target are swappable at runtime); Decorator (changes responsibilities, not the interface); Proxy (same interface, controls access); Facade.

---

## Bridge

Source: https://www.oodesign.com/bridge-pattern

**Intent:** Decouple an abstraction from its implementation so the two can vary independently.

**Use when**
- Two independent dimensions vary, and inheritance would multiply them into a subclass explosion: `Window` × {Linux, macOS}; `PersistenceAPI` × {relational DB, filesystem}; `Notification` × {email, SMS, push}.
- You want to choose or switch the implementation at runtime without the client noticing.

**Structure:** Abstraction holds a reference to an Implementor; RefinedAbstraction extends the Abstraction; Implementor is an interface (it doesn't have to mirror the Abstraction's interface); ConcreteImplementors.

**Consequences:** each hierarchy can be extended without touching the other, and implementations can be configured or switched at runtime.

**Related:** Abstract Factory can create and configure the right Bridge. Strategy has the same UML diagram but is about behavior, whereas Bridge is about structure.

---

## Composite

Source: https://www.oodesign.com/composite-pattern.html

**Intent:** Compose objects into tree structures that represent part-whole hierarchies, so clients treat individual objects and compositions uniformly.

**Use when:** you have a part-whole hierarchy and clients should handle leaves and groups the same way: file system (files and folders), graphics (a line and a group of shapes), UI component trees, org charts, nested menus, rule groups.

**Structure:** Component (shared operations such as `getSize`, `render`, `move`); Leaf; Composite (holds child Components, implements operations by delegating to the children, adds `add`/`remove`/`getChild`); Client uses only Component.

**Design choice:** putting `add`/`remove` on Component gives maximum uniformity, but forces leaves to expose operations they can't support (an ISP/LSP tension). Putting them only on Composite is safer but requires type checks when building the tree. Prefer the safe version unless clients really must manipulate children generically.

**Consequences:** client code is simpler, and new component types can be added without changing clients.

**Related:** Decorator (often used together, sharing the Component parent); Visitor (traverses composites); Iterator; Interpreter (a grammar is a composite).

---

## Decorator

Source: https://www.oodesign.com/decorator-pattern.html

**Intent:** Attach additional responsibilities to an individual object dynamically.

**Use when**
- Responsibilities must be added or removed at runtime, per object.
- Subclassing would require a subclass per combination (`FramedScrollableWindow`, `FramedWindow`, ...).
- In production code, this is the standard way to layer **cross-cutting concerns** (caching, retry, logging, metrics, auth checks) around a service interface without touching it: `new CachingRepo(new RetryingRepo(new SqlRepo()))`.

**Structure:** Component (interface); ConcreteComponent; Decorator (implements Component and wraps a Component); ConcreteDecorators add behavior before or after delegating.

**Hot points**
- Runtime-stacked behavior is **harder to debug**. Keep each decorator single-purpose, and compose them in one visible place (the composition root).
- Decoration order matters (cache-then-retry vs. retry-then-cache). Make it explicit.
- Object identity changes: the decorated object `!==` the inner one.

**Related:** Adapter (changes the interface; Decorator changes responsibilities); Composite (a Decorator is like a Composite with a single child that adds behavior); Proxy (same structure, but controls access); Chain of Responsibility.

---

## Flyweight

Source: https://www.oodesign.com/flyweight-pattern.html

**Intent:** Use sharing to support large numbers of fine-grained objects efficiently. Shared (intrinsic) state lives in the flyweight; varying (extrinsic) state is passed in by the client.

**Use when:** the program needs a huge number of objects whose state is mostly shareable, and memory is a measured problem. Examples: soldiers in a war game (shared sprite and behavior; per-unit position and health), glyphs in a text editor (shared character and font; per-glyph position).

**Structure:** Flyweight (operations take extrinsic state as parameters); ConcreteFlyweight (immutable intrinsic state); FlyweightFactory (pool keyed by intrinsic state, returning the existing instance or creating one); Client (stores and computes extrinsic state).

**Hot points**
- **Flyweights must be immutable.** Shared mutable state is a correctness bug.
- Separating intrinsic from extrinsic state is unintuitive. Keeping extrinsic state correctly tied to its context is the common source of errors.
- If little data is actually shared, the pattern costs more than it saves. Measure first.
- In concurrent code, the factory needs thread-safe lookup, and hot shared objects can become bottlenecks.

**Related:** Factory and Singleton (the flyweight factory is usually a singleton). State and Strategy objects are often flyweights.

---

## Proxy

Source: https://www.oodesign.com/proxy-pattern.html

**Intent:** Provide a placeholder for another object to control access to it, using the same interface.

**Variants and when to use them**
- **Virtual proxy:** defers creating an expensive object until first use (e.g., an image viewer that loads a high-res image only when it's shown). *Cache the real object after creating it.* The site's sample re-creates it on every call, which is a bug.
- **Remote proxy:** a local stand-in for an object in another process or machine (RMI stubs, gRPC/HTTP client stubs).
- **Protection proxy:** checks the caller's permissions before delegating.
- **Smart reference:** adds bookkeeping such as reference counting, access limits, lazy loading from a DB, or locking.

**Structure:** Subject (interface); RealSubject; Proxy (implements Subject, holds or creates the RealSubject, does pre/post work, delegates).

**Hot points**
- Clients must not be able to bypass the proxy for protection proxies. Don't expose the RealSubject.
- Remote proxies hide latency and failure. Surface timeouts and errors explicitly rather than pretending the call is local.
- Lazy creation in a virtual proxy must be thread-safe.

**Related:** Adapter (provides a *different* interface; Proxy keeps the *same* one); Decorator (same structure, but adds responsibilities where Proxy controls access).
