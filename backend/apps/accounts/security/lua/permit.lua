-- Publish a permit after its SQL journal row commits, or consume a password permit.
if redis.call("GET", KEYS[1]) ~= ARGV[1] then return "unavailable" end
local permit = redis.call("GET", KEYS[2])
if ARGV[2] == "confirm" and permit == "pending:" .. ARGV[3] then
    redis.call("SET", KEYS[2], "admitted:" .. ARGV[3], "KEEPTTL")
    return "confirmed"
end
if ARGV[2] == "take" and permit == "admitted:" .. ARGV[3] then
    redis.call("DEL", KEYS[2])
    return "taken"
end
return "unavailable"
