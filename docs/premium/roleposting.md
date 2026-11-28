---
description: >-
  Premium users can take advantage of roleplay features, allowing them to post
  as their characters.
---

# Roleposting

> [!IMPORTANT]
> **Roleposting is for supporters.** [Become a patron](https://www.patreon.com/tiltowait) of any tier to post as your characters.

Roleposting lets you post a message "from" your character rather than your Discord username. It ties in to your **Inconnu** characters' stats and lets you tag, bookmark, and search your posts.

> [!TIP]
> **If your premium membership lapses, you keep your old posts!** You can still edit and delete them and view your bookmarks and tags.

## Posting

```command
/post
```

Opens a dialogue where you write your post: up to **8000 characters** across two fields. **Inconnu** splits long posts across several messages as needed.

Post in text channels, their threads, and forum posts.

![/post uses Discord's modal dialogue.](../assets/post_example.png "/post uses Discord's modal dialogue.")

> [!TIP]
> Write your post in an external editor or the main Discord text box, so you can look at other posts without losing your progress.

In `mentions`, start each mention with `@` or `#`. Roles show but don't ping. To change the "this post only" options permanently, [update the header](../command-reference/characters.md#update-header).

![An example using the "mentions" option.](../assets/post_mentions.png "An example using the \"mentions\" option.")

```command
/pmnh
```

> [!NOTE]
> **Why `/pmnh`?** It's "post, mentions, no header".

### Bookmarks and tags

In the dialogue, you can give the post a **bookmark title**, which lists it in `/bookmarks`, and **tags**, separated by semicolons, for `/tags`. Players use tags to track awakening scenes, Discipline use, rolls of particular Traits, scenes with particular characters, and more.

### Editing and deleting

Right-click your post and choose **Apps → Post: Edit** or **Apps → Post: Delete**. On mobile, long-press the message and tap **Apps**. A long post is split across several messages, so you edit each one separately, up to 2000 characters.

## Finding posts

```command
/bookmarks
```

Bookmarks are listed newest first. Click a bookmark's title to jump to the post.

![Your bookmarks are sorted by most recent first.](../assets/bookmarks.png "Your bookmarks are sorted by most recent first.")

> [!TIP]
> Only you can see your bookmarks, so call them whatever you like.

```command
/tags
```

Tags are listed most-used first, with how many times you've used each. Select tags to see the posts that have all of them, and click the character name to jump to a post.

![You can select multiple tags at once.](../assets/tags_demo.png "You can select multiple tags at once.")

> [!TIP]
> Only you can see your tags, so call them whatever you like.

```command
/search
```

Discord's search has trouble with Roleposts. In particular, `from:` doesn't work with them. `/search` finds your posts, or another player's posts in channels whose history you can read. Another player's posts in private threads only show if you can manage threads in that channel.

> [!TIP]
> `/search` **doesn't** require premium. Anyone can search a premium user's posts.

Click a result's character name or snippet to jump to the post.

![An example of the "summary" mode.](../assets/search_demo.png "An example of the \"summary\" mode.")

> [!NOTE]
> `character` matches the character's name when the post was made. `mentioning` only finds users the author put in `mentions`.

> [!WARNING]
> **Deleted posts** don't appear in `/search`, `/bookmarks`, or `/tags`.

## Server setup

Admins should:

1. Re-invite **Inconnu** with `/invite` if it was added before July 2023 (see [Troubleshooting](#troubleshooting)).
2. Set the **Rolepost changelog channel** and **Rolepost deletion channel** in [`/settings scope:Server`](../advanced/server-settings.md#rolepost-changelog-channel).
3. Try `/post`!

### Changelog channel

When someone edits a post, **Inconnu** posts a notice in the changelog channel. It links to the post, shows what was added and removed, and links to the post's full history on the **Inconnu** website.

![Additions are shown in green. Removals are shown in red.](../assets/rp_changelog.png "The website lets you view all revisions of a given Rolepost.")

### Deletion channel

When someone deletes a post, **Inconnu** posts a notice in the deletion channel, with the author, the channel, the post's contents, and a link to the post's record on the **Inconnu** website. It can be the same channel as the changelog.

> [!WARNING]
> Posts deleted in bulk, or by deleting their channel or thread, get no notice.

## Troubleshooting

Roleposting needs the _Manage Webhooks_ permission. **If Inconnu was invited before July 2023,** re-invite it to add this permission: use `/invite` and click the link. You shouldn't need to kick the bot first, but if re-inviting doesn't work, kick it and invite it again.

> [!TIP]
> **Inconnu** keeps data for 30 days after being kicked, so kicking and re-inviting it **won't delete your players' characters.**
