-- 1. Top 5 most upvoted messages (by net vote score; unvoted messages score 0)
SELECT
    m.id,
    m.subject,
    u.username AS sender,
    m.created_at,
    COALESCE(SUM(v.vote_value), 0) AS net_score
FROM messages AS m
JOIN users AS u
    ON u.id = m.sender_id
LEFT JOIN votes AS v
    ON v.message_id = m.id
GROUP BY m.id, m.subject, u.username, m.created_at
ORDER BY net_score DESC, m.id ASC
LIMIT 5;

-- 2. Messages per tag – count of messages for each tag, ordered by count descending
SELECT
    t.id,
    t.name AS tag_name,
    COUNT(mt.message_id) AS message_count
FROM tags AS t
LEFT JOIN message_tags AS mt
    ON mt.tag_id = t.id
GROUP BY t.id, t.name
ORDER BY message_count DESC, t.name ASC;

-- 3. Most active users – top 5 users by number of messages posted
SELECT
    u.id,
    u.username,
    COUNT(m.id) AS messages_posted
FROM users AS u
LEFT JOIN messages AS m
    ON m.sender_id = u.id
GROUP BY u.id, u.username
ORDER BY messages_posted DESC, u.username ASC
LIMIT 5;

-- 4. Threads with the most replies – top 5 top-level messages by direct child reply count only
SELECT
    parent.id,
    parent.subject,
    u.username AS sender,
    COUNT(direct_reply.id) AS direct_reply_count
FROM messages AS parent
JOIN users AS u
    ON u.id = parent.sender_id
LEFT JOIN messages AS direct_reply
    ON direct_reply.reply_to = parent.id
WHERE parent.reply_to IS NULL
GROUP BY parent.id, parent.subject, u.username
ORDER BY direct_reply_count DESC, parent.id ASC
LIMIT 5;

-- 5. Users who have never voted – users with zero entries in votes
SELECT
    u.id,
    u.username
FROM users AS u
LEFT JOIN votes AS v
    ON v.user_id = u.id
WHERE v.user_id IS NULL
ORDER BY u.username ASC;