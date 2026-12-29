-- Bloodmist Lua JSON Microservice running in a hardware-isolated Petard microVM.
-- Demonstrates custom HTTP status/headers, query & request header inspection, and
-- per-app bloodkey KV namespace isolation (`petard:lua_echo:*`).

local calls = tonumber(kv_get("calls") or "0") + 1
kv_set("calls", tostring(calls))

-- Prove this Lua worker cannot read api_counter's `count` key in bloodkey
local leak_check = kv_get("count")
local iso = "isolated"
if leak_check ~= nil then
  iso = "leaked"
end

local body = req_body()
if body == "" then
  body = "bloodmist"
end

local q = req_query()
local ua = req_header("user-agent") or "unknown"

resp_status(200)
resp_header("Content-Type", "application/json; charset=utf-8")
resp_header("Cache-Control", "no-store")
resp_header("X-Content-Type-Options", "nosniff")
resp_header("X-Bloodmist-Service", "lua_echo")

write('{"service":"lua_echo","runtime":"lua-microvm","method":"' .. json_escape(req_method()) .. '","query":"' .. json_escape(q) .. '","echo":"' .. json_escape(body) .. '","calls":' .. tostring(calls) .. ',"kv_isolation":"' .. iso .. '","ua_len":' .. tostring(#ua) .. '}\n')
