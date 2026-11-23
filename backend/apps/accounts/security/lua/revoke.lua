if redis.call("GET", KEYS[1]) ~= ARGV[1] then return "unavailable" end
for i = 3, 4 do
    if redis.call("GET", KEYS[i]) == ARGV[2] then redis.call("DEL", KEYS[i]) end
end
redis.call("DEL", KEYS[2])
return "revoked"
