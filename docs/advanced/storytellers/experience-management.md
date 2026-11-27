---
description: >-
  Maintain a log of player-character experience gains and expenditures with the
  /experience command group.
---

# Experience Management

```command
/experience award
```

```command
/experience deduct
```

`/experience award` and `/experience deduct` add or remove a character's XP. Players may award and deduct XP for their own characters in the scopes the server's [Experience setting](../server-settings.md#experience) allows. [Storytellers](README.md) can always adjust XP.

```command
/experience log
```

Shows a character's experience log. Storytellers can also right-click a user and choose **Apps → Experience Log**.

```command
/experience remove entry
```

Removes a log entry (Storyteller only). `log_index` is the entry's number in `/experience log`.

The confirmation offers a button to reverse the entry's XP change, such as subtracting 10 lifetime XP for a 10-XP award.

## Bulk experience

```command
/bulk award xp
```

`/bulk award xp` (Storyteller only) awards XP to many characters at once. It opens a dialogue with two fields:

| Parameter       | Description                                                  |
| --------------- | ------------------------------------------------------------ |
| Reason          | The reason the XP is being granted. **Example:** "Weekly XP" |
| Experience list | Characters and the XP to grant, one per line |

Each line of the list follows this format:

```
N xp <@User ID> Character name
```

`<@User ID>` is a user mention, using the player's Discord ID.

If any line has an error, such as a misspelled character name, **no** XP is awarded; **Inconnu** shows which lines it understood and which failed.

### Example

```
5 xp <@1234567890> Nadea Theron
3 xp <@0987654321> Billy Bill
4 xp <@3485734857> Jimmy Maxwell
```
