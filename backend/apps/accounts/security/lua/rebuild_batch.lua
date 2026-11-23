if redis.call("GET", KEYS[1]) ~= ARGV[1] then return "unavailable" end
redis.call("ZADD", KEYS[2], unpack(ARGV, 2))
redis.call("PEXPIRE", KEYS[2], 3600000)
return "replayed"
