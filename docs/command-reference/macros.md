---
description: Commands for creating, rolling, and managing macros.
---

# Macros

New to macros? Start with the [macros guide](../guides/macros.md).

[Supporters](https://www.patreon.com/tiltowait) can also create, edit, and delete macros in the [web app](../premium/web-app.md#macros).

```command
/macro create
```

> [!NOTE]
> `staining` follows the server's [Oblivion Stains](../advanced/server-settings.md#oblivion-stains) setting.

> [!TIP]
> **Example:** A hunting macro with a Difficulty of 3:
>
> ```example
> /macro create name:hunt pool:resolve+medicine hunger:Yes difficulty:3 hunt:Yes comment:Nadea prowls mortuaries for fresh bodies
> ```

```command
/vm
```

> [!NOTE]
> To change the Difficulty, you must also give Hunger, which can be as simple as `hunger` (the character's current Hunger).

> [!TIP]
> **Example:** Rolling _hunt_ with a two-die penalty, current Hunger, and Difficulty 4:
>
> ```example
> /vm syntax:hunt-2 hunger 4
> ```

> [!NOTE]
> **Why `/vm`?** If `/vr` is "vampire roll", `/vm` is "vampire macro". Keeping it out of the `/macro` group makes it faster to type.

```command
/macro update
```

`parameters` takes any number of `KEY=VALUE` pairs:

| Key | Description | Notes |
| --- | --- | --- |
| `name` | The macro's new name | Letters and underscores |
| `pool` | The new pool | Must be a valid pool |
| `hunger` | Whether to use Hunger | `Yes` or `No` |
| `difficulty` | The default Difficulty | 0 or higher |
| `rouses` | Rouse Checks to make | 0–5 |
| `reroll_rouses` | Whether to re-roll the Rouse Checks | `Yes` or `No` |
| `staining` | Whether the Rouse Checks can give a Stain | `Yes` or `No` |
| `hunt` | Offer a menu to slake Hunger on success | `Yes` or `No` |
| `comment` | The comment shown with the roll | |

> [!TIP]
> **Example:** Making _hunt_ a hunt macro and raising its Difficulty to 4:
>
> ```example
> /macro update macro:hunt parameters:hunt=yes difficulty=4
> ```

```command
/macro list
```

> [!NOTE]
> Only you see the list.

```command
/macro delete
```

> [!CAUTION]
> **This is permanent!** There is no confirmation.
