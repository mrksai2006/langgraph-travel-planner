# Behavioral patterns

Source: https://www.oodesign.com/behavioral-patterns/

Behavioral patterns assign responsibilities and define how objects communicate, keeping senders, receivers, and algorithms decoupled.

## Contents
- Chain of Responsibility
- Command
- Interpreter
- Iterator
- Mediator
- Memento
- Observer
- Strategy
- Template Method
- Visitor
- Null Object

---

## Chain of Responsibility

Source: https://www.oodesign.com/chain-of-responsibility-pattern.html

**Intent:** Avoid coupling a request's sender to its receiver by giving several objects a chance to handle it. Chain the handlers and pass the request along until one handles it.

**Use when**
- More than one object may handle a request, and the handler isn't known in advance.
- The set of handlers must be configured dynamically.
- Examples: purchase approval by amount (department head → purchasing → manager), GUI event propagation, HTTP middleware, validation and filter pipelines, spam filters.

**Structure:** Handler (interface plus successor reference); ConcreteHandlers (handle the request or pass it on); Client sends the request to the head of the chain.

**Production-safe implementation:** put traversal in the base class so subclasses can't forget it.
```ts
abstract class Handler {
  private next?: Handler;
  setNext(h: Handler): Handler { this.next = h; return h; }
  handle(req: Request): boolean {           // final: not overridden
    if (this.tryHandle(req)) return true;
    return this.next ? this.next.handle(req) : false;
  }
  protected abstract tryHandle(req: Request): boolean;
}
```
For "every handler sees the request" (a pipeline or middleware), always call `next` regardless of the result.

**Hot points**
- **Broken chain:** a handler that forgets to forward drops the request. The base-class traversal above prevents this.
- **Unhandled requests:** the chain doesn't guarantee handling. Detect the end of the chain (return value, terminal default handler) and fail or log explicitly.
- **Request representation:** use a typed request object, not primitives, so handlers can evolve.
- Decide on the pattern early. Retrofitting it onto existing classes means source changes everywhere.

---

## Command

Source: https://www.oodesign.com/command-pattern.html

**Intent:** Encapsulate a request as an object, so you can parameterize clients with requests, queue or log them, and support undo.

**Use when**
- Requests should be queued, scheduled, executed asynchronously, retried, or logged: job queues, task runners, stock buy/sell orders.
- You need undo/redo (editors, calculators).
- You're building high-level operations or macros from primitive ones.
- The invoker must be decoupled from the code that performs the work (producer/consumer).

**Structure:** Command (`execute()`, optionally `undo()`); ConcreteCommand (binds a Receiver and arguments); Receiver (does the real work); Invoker (stores, queues, or triggers commands); Client (creates commands and sets receivers).

**Variants**
- **Undo:** either snapshot the receiver's state before execution (simple, but memory-heavy; use **Memento**) or implement inverse operations (lean, but more effort).
- **Asynchronous execution:** run commands on a **bounded** thread or worker pool, never one thread per command.
- **Macro commands:** combine with **Composite** to group commands.
- In languages with closures, a command can be a function or closure, unless you need undo, serialization, or metadata.

**Hot points**
- **The invoker must know only the abstract Command.** If it instantiates concrete commands, adding one means editing the invoker (violates OCP).
- Commands should neither be empty pass-throughs nor do all the work themselves: the **receiver** performs the operation.
- Commands that are queued or retried should be idempotent or carry an idempotency key.

---

## Interpreter

Source: https://www.oodesign.com/interpreter-pattern.html

**Intent:** Given a language, define a representation of its grammar and an interpreter that uses it to interpret sentences.

**Use when:** you have a small, simple grammar, such as a light rule engine (`"Owen and (John or (Henry or Mary))"`), a tiny expression language, or Roman-numeral parsing.

**Avoid when:** the grammar is non-trivial or formal. Use a parser generator or parsing library. The site notes the pattern is rarely used because better solutions exist.

**Structure:** AbstractExpression (`interpret(context)`); TerminalExpression; NonterminalExpressions (And, Or, ...) composed into a tree, which is a **Composite**; Context (input and state); Client builds the syntax tree.

**Related:** Composite (Composite gives the structure, Interpreter adds the behavior); Template Method; Visitor (for adding operations to the expression tree).

---

## Iterator

Source: https://www.oodesign.com/iterator-pattern.html

**Intent:** Access the elements of an aggregate sequentially without exposing its underlying representation.

**Use when:** custom collections or trees must be traversable uniformly, possibly with several simultaneous traversals, without leaking internals.

**In practice:** implement the language's iteration protocol (`Iterable`/`Iterator` in Java, `IEnumerable` in .NET, `__iter__`/generators in Python, `[Symbol.iterator]`/generators in JS/TS). Don't hand-roll a parallel API.

**Structure:** Iterator (`hasNext`/`next`); ConcreteIterator (often a private nested class with access to internals); Aggregate (`createIterator()`); ConcreteAggregate.

**Design points**
- **External** iterators (the client drives the loop) vs. **internal** ones (the collection runs a callback, like `forEach`).
- Traversal logic usually lives in the iterator. If it lives in the aggregate, the iterator is just a cursor.

**Hot points**
- **Modification during iteration:** either make the iterator robust (no skipped or duplicated elements) or fail fast: throw when the collection changes underneath an active iterator. Never silently produce wrong results.
- **Multithreading:** an iterator must be robust first, then synchronized. Otherwise iterate over a snapshot.

---

## Mediator

Source: https://www.oodesign.com/mediator-pattern

**Intent:** Define an object that encapsulates how a set of objects interact, so they don't refer to each other directly and their interaction can vary independently.

**Use when**
- A set of objects communicates in well-defined but complex many-to-many ways (form controls that enable or disable one another; chat participants).
- An object is hard to reuse because it references many peers.
- Interaction behavior spread across classes should be customizable without heavy subclassing.

**Structure:** Mediator (interface, needed only if there are several mediators); ConcreteMediator (knows the colleagues and routes communication); Colleagues (hold the mediator and talk only to it).

**Communication options:** colleagues notify the mediator via **Observer**; direct delegation through specialized mediator methods; or **asynchronous messaging** through a queue (pub/sub such as JMS is a mediator).

**Consequences:** coordination logic lives in one place, colleagues are decoupled, many-to-many becomes one-to-many, and extension mostly means extending the mediator.

**Hot points**
- **The mediator becomes a god object.** Keep it to coordination only, and move business logic into colleagues or services. Review and split it as participants grow.
- A mediator that transforms messages is acting as an Adapter. One whose colleagues are passive is a Facade.

---

## Memento

Source: https://www.oodesign.com/memento-pattern.html

**Intent:** Capture and externalize an object's internal state, without violating encapsulation, so it can be restored later.

**Use when:** you need snapshots for undo, rollback, checkpoints, or transaction recovery, and exposing the state directly would break encapsulation.

**Structure**
- **Originator:** creates a memento of its state and restores from one.
- **Memento:** opaque to everyone except the Originator. It offers a narrow interface to the caretaker and a wide one to the originator.
- **Caretaker:** stores mementos and hands them back, and never inspects or modifies them.

**Flow:** the caretaker requests a memento, performs an operation, and on failure or undo passes the memento back for restore (e.g., a transaction manager rolling back table objects).

**Hot points**
- **Memory and time cost** grow with snapshot size and frequency. Consider incremental or diff snapshots, or capped history.
- Mementos should be immutable.
- The caretaker needs lifecycle logic: how many to keep, and when to discard.

**Related:** Command (stores mementos to support undo).

---

## Observer

Source: https://www.oodesign.com/observer-pattern

**Intent:** Define a one-to-many dependency so that when one object changes state, all its dependents are notified and updated automatically.

**Use when**
- A change in one object must be reflected in others without tight coupling (a stock server feeding web, mobile, and SMS clients; a news publisher with email and SMS subscribers).
- New kinds of observers will be added later without changing the subject.
- MVC (views observe the model), UI and event systems, domain events.

**Structure:** Subject (`attach`/`detach`/`notify`); ConcreteSubject (holds state and notifies on change); Observer (`update`); ConcreteObservers. The subject knows only the Observer abstraction.

**Variants**
- **Push vs. pull:** push sends change data, which can send unneeded data and couples the subject to observer needs. Pull sends only a signal and observers query, which costs an extra round trip and risks reading inconsistent state under concurrency. Choose deliberately.
- **Observing several subjects:** pass the subject (or event source) in `update`.
- **Aspects of interest:** let observers subscribe to specific event types.
- **Complex update rules** (many-to-many, notify only after several subjects change): a ChangeManager, which is a **Mediator**.

**Hot points**
- **Notify only after the subject's state is fully consistent.** Enforce this with a Template Method in the base class: mutate, then notify.
- **Document which operations trigger notifications.**
- **Unsubscribe:** forgotten observers leak memory (the "lapsed listener"). Return a disposer from `subscribe`, or use weak references.
- One observer's exception must not stop notification of the others. Isolate failures.
- Beware cascades and cycles (an observer updating the subject inside `update`).

**Related:** Mediator, Template Method, and Factory (create and configure observers externally).

---

## Strategy

Source: https://www.oodesign.com/strategy-pattern.html

**Intent:** Define a family of algorithms, encapsulate each one, and make them interchangeable, so the algorithm varies independently of the clients that use it.

**Use when**
- Classes differ only in behavior, or one algorithm must be selected or swapped at runtime: pricing rules, tax calculators, compression or serialization formats, retry/backoff policies, robot behaviors (aggressive, defensive, normal).
- You'd otherwise write a growing `switch` over modes.

**Structure:** Strategy (interface); ConcreteStrategies; Context (holds a strategy, delegates to it, and doesn't know the concrete type); the Client usually picks the strategy and passes it to the context.

**Variants**
- **Passing data:** give the strategy a parameter object (it may need extending for future strategies), or pass the Context itself (more flexible, but tighter coupling).
- **Optional strategy:** the context has a sensible default and uses a strategy only when one is supplied.
- **Creation by key:** combine with a **Factory** (registration map) so clients pass `"express"` instead of knowing concrete classes.
- In languages with first-class functions, a strategy can be a function.

**Hot point:** clients must understand how the strategies differ, so use the pattern only when the variation is meaningful to them.

**Related:** Bridge (same diagram, but Bridge is structural); Template Method (inheritance-based alternative); State; Flyweight (stateless strategies can be shared).

---

## Template Method

Source: https://www.oodesign.com/template-method-pattern.html

**Intent:** Define the skeleton of an algorithm in a base operation and defer some steps to subclasses, so they can redefine those steps without changing the algorithm's structure.

**Use when**
- The invariant parts of an algorithm should be implemented once, with the varying steps left to subclasses (data import: open → parse → validate → save → close; a trip package with fixed itinerary slots).
- While refactoring, you find duplicated flow across classes and want to pull it into a base class.

**Structure:** AbstractClass (a **final** `templateMethod()` calling primitive operations and hooks); ConcreteClass (implements the primitives).

**Implementation rules**
- **Make the template method non-overridable** (`final`, `sealed`, or by convention).
- **Minimize the number of primitives** subclasses must implement.
- **Provide hooks** (empty `beforeX()`/`afterX()` methods) instead of making subclasses override and call `super`, which they forget.
- If a step needs default code plus extension, split it into a concrete method and an abstract one.
- Use naming conventions: `doX` for primitives, `beforeX`/`afterX` (or `pre`/`post`) for hooks.
- Keep primitives `protected`, not public.

**Hot point:** this is the "Hollywood principle" ("don't call us, we'll call you"): the base class calls the subclass. Inheritance couples the two tightly, so prefer **Strategy** (composition) when the steps vary independently or need runtime swapping.

---

## Visitor

Source: https://www.oodesign.com/visitor-pattern.html

**Intent:** Represent an operation to be performed on the elements of an object structure, so you can add new operations without changing the element classes.

**Use when**
- Many distinct, unrelated operations must run over a structure of heterogeneous types (AST passes such as type-check, optimize, and print; reports over Customer → Order → Item).
- The set of element types is **stable** but new operations keep coming.
- You'd otherwise write `instanceof` chains.

**Avoid when:** new element types are added often. Every visitor must then change, which is the main drawback. Languages with sealed types and exhaustive pattern matching (Kotlin, Scala, Rust, TS discriminated unions, modern Java) often make a `match` with exhaustiveness checks the simpler choice.

**Structure:** Visitor (`visitA`, `visitB`, ...); ConcreteVisitor (one operation); Element (`accept(visitor)`); ConcreteElement (`accept` calls `visitor.visitX(this)`); ObjectStructure (iterates over the elements, possibly a Composite whose `accept` recurses into children).

**Hot points**
- Adding a visitor is easy; adding an element type is hard.
- Visitors need element data, so elements expose more public accessors, which weakens encapsulation.
- Reflection-based dispatch with a `defaultVisit` fallback eases adding types but costs performance and type safety.
- Visitors may carry state (accumulators) across a traversal. Don't reuse a stateful visitor across concurrent traversals.

**Related:** Composite (the structure being visited); Iterator (traverses homogeneous collections, where the client defines the operation); Interpreter.

---

## Null Object

Source: https://www.oodesign.com/null-object-pattern.html

**Intent:** Provide a do-nothing object as a surrogate for a missing one, so collaborators need no null checks.

**Use when**
- A collaborator is optional: logging disabled, no-op metrics, no notifier configured, a default discount of zero.
- Template steps are sometimes skipped.
- You're retiring old functionality: swap in a null object without touching callers.

**Structure:** AbstractClass/interface; RealClass; NullClass (implements every operation as a safe no-op or neutral value); the Client uses the abstraction and never checks which it got.

**Variants:** a **Factory** returns the real or the null implementation based on config. With **Template Method**, a do-nothing concrete step avoids conditionals.

**Hot points (general practice)**
- Use a Null Object only where "do nothing" is genuinely correct behavior. If absence is an error, fail loudly instead of hiding a bug.
- Null objects are stateless, so share a single instance.
