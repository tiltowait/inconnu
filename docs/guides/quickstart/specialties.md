# Specialties

You can add specialties in the [character wizard](creating-a-character.md) or later, with `/specialties add`.

> [!NOTE]
> **Adding specialties**
>
> ```example
> /specialties add specialties:<TRAIT1>=<SPEC1>, [SPEC2], ...; [TRAIT2]=...
> ```

You can add several specialties at once. Separate them with commas, and separate Traits with semicolons.

> [!TIP]
> **Example:** Nadea has a Medicine specialty called _Cadavers_.
>
> ```example
> /specialties add specialties:Medicine=Cadavers
> ```

Removing them uses the same syntax:

> [!WARNING]
> **Removing specialties**
>
> ```example
> /specialties remove specialties:<TRAIT1>=<SPEC1>, [SPEC2], ...; [TRAIT2]=...
> ```

### Listing specialties

`/traits list` shows your specialties near the bottom:

![Discord screenshot showing specialties in Traits list](../../assets/specialties_list.png "Example display")

### Rolling

To roll with a specialty, use dot syntax: a Brawl specialty called Kindred is `brawl.kindred`.

```example
/roll pool:strength + brawl.kindred hunger:Use Current (or 0 for Mortals) difficulty:2
```

> [!NOTE]
> Shorthand works here, too: `brawl.kin`, `b.k`, or even `.k`, as long as it's unambiguous.

The specialty adds a die to your pool and shows in parentheses after the Skill, like "Brawl (Kindred)".

![Discord screenshot showing a roll with a specialty](../../assets/specialty_output.png "Example output")
