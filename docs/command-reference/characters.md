---
description: Commands for creating, displaying, and updating characters.
---

# Characters

New to **Inconnu**? Start with the [Quickstart](../guides/quickstart/README.md).

## Creating

```command
/character wizard
```

> [!TIP]
> Once your character exists, add [Traits](traits.md) for anything the wizard didn't cover.

```command
/character import
```

> [!NOTE]
> Export the character from [Progeny](https://progeny.odin-matthias.de/) as JSON. Files can be up to 1 MB.

## Viewing and updating

```command
/character display
```

The **Traits** button shows the character's Attributes, Skills, and other Traits. If you have several characters and don't name one, you can pick from a list.

You can also right-click a user and choose **Apps → Stats**. Only Storytellers can see other players' characters this way.

```command
/character update
```

`parameters` takes any number of `KEY=VALUE` pairs:

| Key | Description |
| --- | --- |
| `name` | The character's new name |
| `splat` | The character type: `vampire`, `mortal`, `ghoul`, or `thinblood` |
| `health` | Maximum Health |
| `willpower` | Maximum Willpower |
| `humanity` | Humanity |
| `sh` | Superficial Health damage |
| `ah` | Aggravated Health damage |
| `sw` | Superficial Willpower damage |
| `aw` | Aggravated Willpower damage |
| `stains` | Stains |
| `hunger` | Hunger |
| `potency` | Blood Potency |

Numeric keys take `+X` or `-X` to adjust the current value, or `X` to set it. `health` and `willpower` take only `X`. To change XP, see [Experience Management](../advanced/storytellers/experience-management.md).

> [!TIP]
> **Example:** _Add_ 2 Superficial Health damage, _set_ Aggravated Health damage to 1, and _add_ a Stain:
>
> ```example
> /character update parameters:sh+2 ah=1 stains+1 character:Nadea
> ```

> [!WARNING]
> Lowering maximum Health or Willpower too far loses damage.

```command
/character adjust
```

[Supporters](https://www.patreon.com/tiltowait) can also edit the whole sheet at once in the [web app](../premium/web-app.md#editing).

```command
/character delete
```

> [!CAUTION]
> **This cannot be undone!** **Inconnu** asks you to confirm first. Deleting a character also deletes its Traits, macros, and images.

## Profiles

```command
/character profile
```

Profiles are public: anyone can view anyone's, including by right-clicking a user and choosing **Apps → Profile**. [Supporters](https://www.patreon.com/tiltowait) can also add [images](../premium/character-images.md).

```command
/character convictions
```

You can also right-click a user and choose **Apps → Convictions**. Only Storytellers can see other players' Convictions.

## RP headers

Many play-by-post servers start posts with a header showing the character's status, such as the scene's location and Blush of Life. **Inconnu** can post these for you.

```command
/update header
```

Opens a dialogue to set the scene's location, Blush of Life, evident Merits and Flaws, and temporary effects.

```command
/header
```

### Fixing mistakes

Right-click a posted header and choose **Apps → Header: Edit** to change its location or temporary effects, or **Apps → Header: Delete** to remove it.

> [!NOTE]
> **Menu not showing up?** The Android Discord app can be finicky with context menus, or you may lack permission to use them in the channel. Ask your server admin.
