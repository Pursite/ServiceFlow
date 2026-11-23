-- KEYS: readiness, permit, challenge, active pointer.
if redis.call("GET", KEYS[1]) ~= ARGV[1] then return "unavailable" end
if redis.call("GET", KEYS[2]) ~= "admitted:verify:" .. ARGV[2] then
    return "unavailable"
end
redis.call("DEL", KEYS[2])
local raw = redis.call("GET", KEYS[3])
if not raw then return "invalid" end
local challenge = cjson.decode(raw)
if challenge.state ~= "active" or challenge.binding ~= ARGV[3]
    or redis.call("GET", KEYS[4]) ~= challenge.id or redis.call("PTTL", KEYS[3]) <= 0 then
    return "invalid"
end

-- Full-length comparison of fixed-size digests. ARGV never contains the raw OTP.
local difference = 0
for i = 1, 64 do
    difference = bit.bor(difference, bit.bxor(string.byte(challenge.digest, i), string.byte(ARGV[4], i)))
end
if difference ~= 0 then
    challenge.attempts = challenge.attempts + 1
    if challenge.attempts >= 5 then
        challenge.state = "exhausted"
        challenge.digest = nil
        redis.call("DEL", KEYS[4])
    end
    redis.call("SET", KEYS[3], cjson.encode(challenge), "KEEPTTL")
    return "invalid"
end
challenge.state = "consumed"
challenge.digest = nil
redis.call("SET", KEYS[3], cjson.encode(challenge), "KEEPTTL")
redis.call("DEL", KEYS[4])
return "consumed"
