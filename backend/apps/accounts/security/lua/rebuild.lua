if redis.call("GET", KEYS[1]) ~= ARGV[1] then return "unavailable" end
redis.call("SET", KEYS[2], ARGV[1])
redis.call("DEL", KEYS[1])
return "ready"
