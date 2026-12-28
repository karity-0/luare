local service = game:GetService("HttpService")
local request = {
    Url = "https://example.invalid/demo",
    Method = "GET",
}
local response = service:RequestAsync(request)
print("unrelated")
local ok = pcall(loadstring, response.Body)
return ok
