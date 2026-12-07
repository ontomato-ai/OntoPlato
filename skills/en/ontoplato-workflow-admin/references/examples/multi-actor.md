# Multi-actor WorkItems and completion policies

Use `actor.expansion`, `actor.multiplicity`, and `completionPolicy` together.

| Requirement | expansion | multiplicity | completionPolicy |
| --- | --- | --- | --- |
| One person completes once | `none` | `single` | `singleImmediate` |
| Every role member completes | `actors` | `perUnit` | `all` |
| Any one member completes | `actors` | `perUnit` | `any` |
| At least N members complete | `actors` | `perUnit` | `{"kind":"quorum","count":N}` |
| At least N percent complete | `actors` | `perUnit` | `{"kind":"percentage","percent":N}` |
| Each input row is handled by its owner | `items` | `perUnit` | usually `all` |
| Rejected outcomes return to their owners | `outcomes` with `selection:"rejected"` | `perUnit` | usually `all` or `manual` |

## Everyone must complete

Use `expansion:{kind:"actors"}`, `multiplicity:"perUnit"`, and `completionPolicy:"all"`. Each effective role member gets an independent WorkItem; the node completes after all of them finish.

## Any one response is enough

Use the same actor expansion with `dispatch:"assign"` and `completionPolicy:"any"`. An `actors` expansion cannot use `claim`; each expanded member receives an assigned WorkItem. The first completion finishes the node and cancels remaining WorkItems.

## Quorum

Use `completionPolicy:{"kind":"quorum","count":2}`. The count must be achievable from the expanded actor set.

## Per-item and per-outcome work

`expansion:{kind:"items",source:"employees"}` with `eligible:{kind:"itemOwner"}` creates one WorkItem per input item and restricts it to that owner.

After a review node, `expansion:{kind:"outcomes",sourceNode:"hr-review",selection:"rejected"}` with `eligible:{kind:"outcomeOwner"}` returns only rejected outcomes to their original owners.

## Common mistakes

- `all` is parallel fan-out plus all completions, not an ordered chain.
- `any` cancels remaining WorkItems when one succeeds.
- `expansion:"actors"` means role members, not the role object itself.
- A selector chooses one person; it is not a multi-actor strategy.
- `caseScoped=true` makes only the current assignee eligible.
