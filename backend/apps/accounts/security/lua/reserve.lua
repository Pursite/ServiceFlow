-- KEYS: readiness marker, permit, rate dimensions.
-- ARGV: marker, operation, binding, admission UUID, then limit/window/cooldown triples.
if redis.call("GET", KEYS[1]) ~= ARGV[1] then return {"unavailable"} end
local timestamp = redis.call("TIME")
local now = tonumber(timestamp[1]) * 1000 + math.floor(tonumber(timestamp[2]) / 1000)
local wait = 0
for i = 3, #KEYS do
    local index = 5 + (i - 3) * 3
    local limit = tonumber(ARGV[index])
    local window = tonumber(ARGV[index + 1])
    local cooldown = tonumber(ARGV[index + 2])
    local boundary = "(" .. (now - window)
    local count = redis.call("ZCOUNT", KEYS[i], boundary, "+inf")
    if count >= limit then
        local oldest = redis.call(
            "ZRANGEBYSCORE", KEYS[i], boundary, "+inf", "WITHSCORES", "LIMIT", count - limit, 1
        )
        wait = math.max(wait, tonumber(oldest[2]) + window - now)
    end
    if cooldown > 0 then
        local latest = redis.call("ZREVRANGE", KEYS[i], 0, 0, "WITHSCORES")
        if #latest > 0 then wait = math.max(wait, tonumber(latest[2]) + cooldown - now) end
    end
end
if wait > 0 then return {"limited", math.ceil(wait / 1000)} end
if redis.call("EXISTS", KEYS[2]) ~= 0 then return {"unavailable"} end

-- Publish the pending permit last. An incomplete write can only spend budget.
for i = 3, #KEYS do
    redis.call("ZREMRANGEBYSCORE", KEYS[i], "-inf", now - 3600000)
    redis.call("ZADD", KEYS[i], now, ARGV[4])
    redis.call("PEXPIRE", KEYS[i], 3600000)
end
redis.call("SET", KEYS[2], "pending:" .. ARGV[2] .. ":" .. ARGV[3], "PX", 30000)
return {"reserved", now}
