---
description: The /roll and /vr commands.
---

# Rolls

New to rolling? Start with [Just the basics](../../guides/quickstart/just-the-basics.md) and [Rolling with Traits](../../guides/quickstart/rolling-with-traits.md).

```command
/roll
```

> [!NOTE]
> See [Impairment](impairment.md) for `impairment_category` and [Hidden dice](hidden-dice.md) for `dice`.

```command
/vr
```

> [!TIP]
> **Example:** Intelligence + Investigation, with current Hunger, at Difficulty 3:
>
> ```example
> /vr syntax:intelligence+investigation hunger 3
> ```

Hunger can be a number, `hunger` (your current Hunger; any abbreviation works, even `h`), or simple math like `hunger + 1`. Difficulty must be a number. Traits go only in the pool.

### Trait shorthand

You only need to type enough of a Trait's name to identify it. **Inconnu** finds every Trait starting with what you typed; if only one matches, that's the Trait.

The standard character sheet has seven Traits starting with "S": Science, Stamina, Stealth, Streetwise, Strength, Subterfuge, and Survival. `s` matches all seven, and `st` still matches four, but `sta` matches only Stamina. So this rolls Intelligence + Investigation with current Hunger at Difficulty 3:

```example
/vr syntax:inte+inv hun 3
```

> [!NOTE]
> Macros save the full Trait names, so later Traits can't make them ambiguous.

> [!WARNING]
> [Custom Traits](../../guides/quickstart/custom-traits.md) count, too. Add a Trait called "Staking", and you'll need `stam` for Stamina and `stak` for Staking.
