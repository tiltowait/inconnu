# Disciplines & powers

**Inconnu** tracks your character's Discipline ratings and known powers. Names don't have to be official; call them whatever you like!

> [!NOTE]
> **Adding Disciplines**
>
> ```example
> /disciplines add disciplines:<DISC1=RATING>; [DISC2=RATING2]; ...
> ```
>
> You can add multiple Disciplines at once, separated by semicolons.

> [!TIP]
> **Example**
>
> Adding Auspex 2 and Oblivion 3 to a character:
>
> ```example
> /disciplines add disciplines:Auspex=2; Oblivion=3
> ```

### Powers

You can also add powers to a Discipline and roll them like specialties. Unlike specialties, they don't add dice; they just make your roll output clearer.

The syntax matches [adding specialties](specialties.md):

> [!NOTE]
> **Adding powers**
>
> ```example
> /powers add powers:<DISC1>=<POWER1>, [POWER2], ...; [DISC2]=...
> ```

> [!TIP]
> **Example**
>
> ```example
> /powers add powers:Potence=Lethal Body, Prowess; Auspex=Sense the Unseen
> ```

Removing and rolling powers work the same way, and `/traits list` shows your Disciplines and powers.

> [!NOTE]
> **Power bonus is automatically added** to rolls that include a Discipline if your Blood Potency is 2 or higher! No need to use a custom Trait.
