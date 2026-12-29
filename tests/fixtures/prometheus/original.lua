local count = 3
local sum = 0
for i = 1, count do
    sum = sum + i
end
if sum > 4 then
    result = sum * 2
else
    result = -1
end
print("total", result)
return result
