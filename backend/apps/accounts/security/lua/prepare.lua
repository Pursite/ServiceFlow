-- KEYS: readiness, permit, challenge, pending pointer, recent code fingerprints.
if redis.call("GET", KEYS[1]) ~= ARGV[1] then return {"unavailable"} end
if redis.call("GET", KEYS[2]) ~= "admitted:issue:" .. ARGV[2] then
    return {"unavailable"}
end
if redis.call("EXISTS", KEYS[3]) ~= 0 then return {"unavailable"} end
local challenge = cjson.decode(ARGV[3])
if KEYS[6] then
    local raw_previous = redis.call("GET", KEYS[6])
    if not raw_previous then return {"resend_unavailable"} end
    local previous = cjson.decode(raw_previous)
    if previous.state ~= "active" or previous.binding ~= challenge.binding
        or redis.call("GET", KEYS[7]) ~= previous.id then
        return {"resend_unavailable"}
    end
    challenge.predecessor = previous.id
end
local ttl = tonumber(ARGV[4])
local timestamp = redis.call("TIME")
local now = tonumber(timestamp[1]) * 1000 + math.floor(tonumber(timestamp[2]) / 1000)
redis.call("ZREMRANGEBYSCORE", KEYS[5], "-inf", now)
if redis.call("ZSCORE", KEYS[5], challenge.fingerprint) then return {"reused_code"} end

-- The new code remains pending until backed by a committed SQL outbox row.
redis.call("DEL", KEYS[2])
challenge.expires_ms = now + ttl
redis.call("ZADD", KEYS[5], challenge.expires_ms, challenge.fingerprint)
redis.call("PEXPIRE", KEYS[5], 300000)
redis.call("SET", KEYS[3], cjson.encode(challenge), "PX", ttl)
redis.call("SET", KEYS[4], challenge.id, "PX", ttl)
return {"prepared", challenge.expires_ms}
