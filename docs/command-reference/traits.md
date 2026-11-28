---
description: Commands for adding, updating, and removing Traits.
---

# Traits

New to **Inconnu**? The [Quickstart](../guides/quickstart/README.md) walks you through Traits.

[Supporters](https://www.patreon.com/tiltowait) can also edit Traits, specialties, and powers in the [web app](../premium/web-app.md#editing).

## What are Traits?

A Trait is anything you can roll: Attributes, Skills, Disciplines, and any custom Traits you add. Specialties and Discipline powers attach to a Trait.

The character wizard sets your Attributes, Skills, and (for vampires) Blood Potency. You can add, update, and remove Traits whenever you like.

These commands separate Traits with semicolons (`;`) and specialties with commas.

> [!WARNING]
> **Universal Traits:** Every character has `willpower` and `humanity`, and vampires also have `hunger`, `surge`, `potency`, and `bane` (Bane Severity). You can roll them, and they update with your character's trackers, but you can't create or delete Traits with those names.

## Managing Traits

```command
/traits add
```

> [!TIP]
> **Example:** Adding Oblivion 4, Fortitude 2, and a custom Trait, Night Driving 2:
>
> ```example
> /traits add traits:Oblivion=4; Fortitude=2; Night Driving=2 character:Nadea
> ```

> [!CAUTION]
> Adding a Trait that already exists is an error. Use `/traits update` instead.

```command
/traits update
```

> [!NOTE]
> Use each Trait's full name.

> [!TIP]
> **Example:** Raising Nadea's Awareness to 3:
>
> ```example
> /traits update traits:Awareness=3 character:Nadea
> ```

```command
/traits rename
```

> [!NOTE]
> Macros that use the Trait are updated, too. Attributes and Skills can't be renamed.

> [!TIP]
> **Example:** Renaming Nadea's Night Driving to Getaway Driving:
>
> ```example
> /traits rename trait:Night Driving new_name:Getaway Driving character:Nadea
> ```

```command
/traits list
```

You can also right-click a user and choose **Apps → Traits**. Only Storytellers can see other players' Traits.

```command
/traits delete
```

> [!TIP]
> **Example:** Removing Oblivion and Fortitude:
>
> ```example
> /traits delete traits:Oblivion; Fortitude character:Nadea
> ```

> [!CAUTION]
> **This is permanent!** There is no confirmation.

## Disciplines

The same as the `/traits` commands, but for Disciplines. See [Disciplines & powers](../guides/quickstart/disciplines-and-powers.md).

```command
/disciplines add
```

```command
/disciplines update
```

```command
/disciplines remove
```

## Specialties

See [Specialties](../guides/quickstart/specialties.md).

```command
/specialties add
```

```command
/specialties remove
```

## Powers

See [Disciplines & powers](../guides/quickstart/disciplines-and-powers.md).

```command
/powers add
```

```command
/powers remove
```
