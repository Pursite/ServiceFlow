-- KEYS: readiness, challenge, pending pointer, active pointer.
if redis.call("GET", KEYS[1]) ~= ARGV[1] then return "unavailable" end
local raw = redis.call("GET", KEYS[2])
if not raw then return "invalid" end
local challenge = cjson.decode(raw)
if challenge.delivery_id ~= ARGV[2] or challenge.binding ~= ARGV[4] then
    return "invalid"
end
local ttl = redis.call("PTTL", KEYS[2])
if ttl < tonumber(ARGV[3]) or ttl <= 0 then return "invalid" end
if challenge.state == "active" then
    return redis.call("GET", KEYS[4]) == challenge.id and "active" or "invalid"
end
if challenge.state ~= "pending" or redis.call("GET", KEYS[3]) ~= challenge.id then
    return "invalid"
end

if challenge.predecessor and redis.call("GET", KEYS[4]) ~= challenge.predecessor then
    return "invalid"
end

-- The active pointer is authoritative and is written after the challenge is complete.
challenge.state = "active"
redis.call("SET", KEYS[2], cjson.encode(challenge), "KEEPTTL")
redis.call("SET", KEYS[4], challenge.id, "PX", ttl)
redis.call("DEL", KEYS[3])
return "active"
