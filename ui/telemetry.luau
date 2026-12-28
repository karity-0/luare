local samples = { 8, 17, 35, 12, 28 }
local threshold = 20

local function classify(value)
    if value >= threshold then
        return "high"
    else
        return "normal"
    end
end

local function report(values)
    local count = 0
    for index, value in ipairs(values) do
        local label = classify(value)
        if label == "high" then
            count = count + 1
        end
        print(index, label)
    end
    return count
end

local total = report(samples)
print("Above threshold", total)
