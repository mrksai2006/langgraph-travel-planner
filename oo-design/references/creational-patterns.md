# Creational patterns

Source: https://www.oodesign.com/creational-patterns

Creational patterns control *how objects get made*, so client code depends on abstractions and not on concrete constructors.

## Contents
- Singleton
- Factory (simple factory with registration)
- Factory Method
- Abstract Factory
- Builder
- Prototype
- Object Pool

---

## Singleton

Source: https://www.oodesign.com/singleton-pattern

**Intent:** Ensure a class has exactly one instance, and provide a global point of access to it.

**Use when:** there must be exactly one instance managing a shared internal or external resource: logger, configuration cache, a shared hardware or serial port, an ID-issuing factory.

**Avoid when:** you only want convenient access. Global access ties every client to the class name, so swapping or faking the instance means changing every reference. **Prefer creating one instance in the composition root and injecting it.** In module-based languages (Python, JS/TS), a module-level instance is the idiomatic singleton.

**Structure:** a private constructor; a static field holding the instance; a static `getInstance()`.

**Variants**
- **Eager:** a static field initialized at class load. Simple and thread-safe; prefer it unless construction is expensive.
- **Lazy with double-checked locking:** created on first use. Needs correct memory semantics (e.g., `volatile` in Java). Plain `synchronized` access is safe but slow.
- **Protected constructor for subclassing:** impractical. Same-package code can still construct the class, and callers must change to reference the subclass.

**Hot points (production pitfalls)**
- **Multithreading:** creation and all access to mutable state must be synchronized.
- **Serialization:** deserializing can create a second instance. Implement the resolve hook (`readResolve`) to return the existing instance.
- **Class loaders:** two class loaders mean two "singletons".
- **Testability:** global state leaks between tests. Provide a reset hook or, better, inject the instance.

**Related:** factories (Factory, Abstract Factory, Flyweight factory) are commonly singletons.

---

## Factory (simple factory with registration)

Source: https://www.oodesign.com/factory-pattern

**Intent:** Create objects without exposing instantiation logic to the client, and return them through a common interface.

**Use when:** you have many objects of the same base type that you handle as the abstract type, and new types will be added (e.g., a drawing app creating a `Shape` from a menu-selected key).

**Avoid when:** there are only one or two concrete types and no sign of more. It's unnecessary complexity. If client code keeps checking and casting to concrete types after creation, reconsider the design.

**Structure:** Client → Factory (`create(key)`) → AbstractProduct ← ConcreteProducts.

**Variants, from worst to best**
1. **switch/if on an ID:** simplest, but every new product edits the factory (violates OCP). Acceptable only as a temporary stub.
2. **Registration via reflection:** a `Map<key, Class>`; products register themselves. No factory edits, but reflection is slower and not available in every language.
3. **Registration without reflection (preferred):** a `Map<key, creator>`, where the creator is a constructor function, lambda, or prototype instance with `create()`. The factory knows no concrete types.
4. **Factory Method subclasses per product:** more classes and per-factory initialization. Use only when creation needs per-product setup.

**Hot points**
- Unknown keys must fail loudly: throw a descriptive error, not `return null`.
- Ensure products are registered before first use. Explicit registration in the composition root is more reliable than static-initializer side effects.

**Related:** Singleton (the factory is usually one instance), Factory Method, Abstract Factory, Prototype.

---

## Factory Method (Virtual Constructor)

Source: https://www.oodesign.com/factory-method-pattern

**Intent:** Define an interface for creating an object, but let subclasses decide which class to instantiate.

**Use when:** a class (often a framework base class) knows *when* it needs an object but can't know *which* concrete type. For example, a document framework's `Application.createDocument()` is overridden by `DrawingApplication` to return a `DrawingDocument`.

**Avoid when:** a simple registration factory or an injected creator function would do. Factory Method adds a subclass per product type.

**Structure:** Product, ConcreteProduct; Creator declares `factoryMethod(): Product` and calls it; ConcreteCreator overrides it.

**Variants**
- **Abstract creator, no default:** subclasses must supply the product.
- **Concrete creator with a default product:** subclasses override only to customize.

**Consequences:** decouples the application from concrete product classes and provides customization hooks. It works only for a family of products sharing a base type.

**Hot point:** robust and widely used, but it adds complexity. Use it only when you truly need subclass-controlled creation.

---

## Abstract Factory

Source: https://www.oodesign.com/abstract-factory-pattern

**Intent:** Provide an interface for creating *families* of related objects without specifying their concrete classes (a "factory of factories").

**Use when**
- The system is configured with one of several product families (US vs. UK address and phone formats; Motif vs. Windows look and feel; AWS vs. GCP clients).
- Products from one family must be used together, never mixed.
- Clients should depend only on product interfaces.

**Structure:** AbstractFactory declares `createA()` and `createB()`; each ConcreteFactory creates one family; AbstractProducts; the Client uses only the abstract types. Pick the concrete factory once, in the composition root or from config.

**Variants**
- Concrete factories are usually **singletons**, since one per family is enough.
- Products created via **Factory Method** (one subclass per family) or via **Prototype** (the factory is configured with prototypes to clone, which gives fewer classes).
- A **single parameterized `create(kind)`** makes adding product kinds easy but loses type safety.

**Consequences:** swapping a whole family is easy, and consistency within a family is enforced. **Adding a new product kind is hard**, because it changes the AbstractFactory interface and every concrete factory. Use the pattern when the set of product kinds is stable and families vary.

---

## Builder

Source: https://www.oodesign.com/builder-pattern.html

**Intent:** Separate the construction of a complex object from its representation, so the same construction process can create different representations.

**Use when**
- The algorithm for assembling an object is independent of its parts (e.g., an RTF reader directing an ASCII, TeX, or HTML converter).
- Several representations must be built from the same steps (e.g., a UI form built differently for admin and student users).
- In everyday code: objects with many optional parameters, where a fluent builder beats a telescoping constructor and produces an immutable result.

**Structure:** Builder (part-building steps), ConcreteBuilder (assembles and returns the product), Director (calls the steps in order), Product. The Client picks the ConcreteBuilder and hands it to the Director.

**Builder vs. Abstract Factory:** with Abstract Factory, the client creates each product directly. With Builder, the client instructs the builder step by step and then asks for the finished result; how it's assembled is the builder's business.

**Hot points**
- Don't force a common parent class on products from different builders if they differ structurally.
- The Director is coupled to the Builder's step interface, so keep that interface stable.
- Validate invariants in `build()`, so a half-built object can never escape.

---

## Prototype

Source: https://www.oodesign.com/prototype-pattern.html

**Intent:** Specify the kinds of objects to create using a prototypical instance, and create new objects by copying it.

**Use when**
- The classes to instantiate are decided at runtime.
- You want to avoid a parallel hierarchy of factories.
- Cloning a configured instance is cheaper or more convenient than constructing one (e.g., data loaded from a DB once and cloned per analysis; maze rooms and doors parameterized by prototypes).

**Structure:** Prototype declares `clone()`; ConcretePrototype implements it; the Client asks a prototype to clone itself.

**Variants and hot points**
- **Prototype manager:** a registry (map) of named prototypes. In effect, a registration factory that clones instead of constructing.
- **Shallow vs. deep copy:** a shallow clone shares mutable sub-objects, a classic source of bugs. Deep-clone complex prototypes, or share references deliberately and document it.
- **Initializing clones:** `clone()` can't take parameters, so provide an `initialize(...)` or setters for per-copy state.

---

## Object Pool

Source: https://www.oodesign.com/object-pool-pattern.html

**Intent:** Reuse and share objects that are expensive to create.

**Use when:** several clients need the same kind of stateless, expensive resource, such as database connections or remote objects, and you need to cap how many exist.

**Prefer:** the pool built into your platform or library (DB driver pools, HTTP connection pools, thread pools). Hand-roll one only when none exists.

**Structure:** Reusable (the pooled resource); Client; ReusablePool with `acquire()` and `release()`. Acquire returns a free instance, else creates one if under the limit, else waits, throws, or returns empty. Release marks the instance available; it doesn't destroy it.

**Hot points**
- **Clients must release.** A forgotten release leaks the resource, and the page notes this has crashed applications. Guarantee release structurally (`try/finally`, `with`, `using`, `defer`). Add timeout-based reclamation of stale checkouts.
- **Exhaustion and creation failure:** decide on wait-with-timeout, throw, or return empty, and always tell the client.
- **Thread safety:** `acquire` (and pool creation) must be synchronized so two threads never get the same instance.
- **Reset state on release**, so the next client gets a clean object.

**Related:** Singleton (the pool itself); Prototype (an alternative performance approach: clone instead of reuse).
