local function fails(message, fn, ...)
    local ok, reason = pcall(fn, ...)
    assert(not ok and type(reason) == "string" and string.find(reason, message, 1, true), tostring(reason))
end

local voice = game:GetService("VoiceChatInternal")
assert(select("#", voice:GetMicDevices()) == 0)
assert(voice:SubscribePauseAll(true) == true)
assert(voice:SubscribePause(0, true) == false and voice:IsSubscribePaused(0) == false)
assert(voice:PublishPause(true) == false and voice:IsPublishPaused() == true)
assert(voice:SubscribePauseAll("FaLsE") == true)
fails("Unable to cast string to bool", voice.SubscribePauseAll, voice, "0")
assert(voice:IsVoiceEnabledForUserIdAsync(-1) == false)
assert(select("#", voice:Leave()) == 0)

local ads = game:GetService("AdService")
local query = ads.GetAdAvailabilityNowAsync
local a = query(ads, Enum.AdFormat.RewardedVideo)
assert(a.AdAvailabilityResult == Enum.AdAvailabilityResult.InternalError)
a.AdAvailabilityResult = nil
assert(query(ads, "RewardedVideo").AdAvailabilityResult == Enum.AdAvailabilityResult.InternalError)
fails("Request failed", ads.GetCampaignEligibilityAsync, ads, "unknown")

local cap = game:GetService("CaptureService")
assert(select("#", cap:StopVideoCapture()) == 0)
fails("Unexpected status code", cap.CheckUploadCaptureStatusAsync, cap, " \t")
local result = table.pack(cap:CheckUploadCaptureStatusAsync("offline"))
assert(result.n == 2 and result[1] == Enum.UploadCaptureResult.UploadPending and result[2] == 0)
for _, name in {"Capture", "ScreenshotCapture", "VideoCapture", "AdReward"} do
    fails("Unable to create an Instance", Instance.new, name)
end

local p = game.Players.LocalPlayer
local social = game:GetService("SocialService")
fails("Server RunContext", social.PromptLinkSharing, social, p)
fails("Server RunContext", social.PromptLinkSharingAsync, social, p, {})
fails("not yet enabled", social.PromptRateExperienceAsync, social)
for _, id in {"0", "1e2", "1.5", "+3", " 1", "-3", "9223372036854775808"} do
    fails("invalid event id", social.GetExperienceEventAsync, social, id)
    fails("invalid event id", social.PromptRsvpToEventAsync, social, id)
end
assert(select("#", social:GetExperienceEventAsync("123")) == 1)
assert(social:GetExperienceEventAsync("123") == nil)
local commerce = game:GetService("CommerceService")
fails("Invalid commerceProductId", commerce.GetCommerceProductInfoAsync, commerce, "1.5")
fails("HTTP 400", commerce.GetCommerceProductInfoAsync, commerce, "12")
fails("HTTP 400", commerce.GetCommerceProductInfoAsync, commerce, string.rep("9", 20))
fails("Invalid commerceProductId", commerce.GetCommerceProductInfoAsync, commerce, string.rep("0", 21))
local market = game:GetService("MarketplaceService")
fails("amount must be a positive integer", market.PromptRobuxTransferAsync, market, p, 1, 0)
local rec = game:GetService("RecommendationService")
fails("CustomContexts must be a table", rec.GenerateItemListAsync, rec, {ConfigName = "x", LocationId = "y", CustomContexts = {}})
fails("Failed to fetch", rec.GenerateItemListAsync, rec, {ConfigName = "x", LocationId = "y"})

local avatar = game:GetService("AvatarEditorService")
local notify = game:GetService("ExperienceNotificationService")
local complete = 0
avatar.PromptAllowInventoryReadAccessCompleted:Connect(function() complete += 1 end)
notify.OptInPromptClosed:Connect(function() complete += 1 end)
assert(select("#", avatar:PromptAllowInventoryReadAccess()) == 0)
fails("currently in progress", avatar.PromptAllowInventoryReadAccess, avatar)
fails("Permission must be obtained", avatar.GetInventory, avatar, {})
assert(select("#", notify:PromptOptIn()) == 0)
notify:PromptOptIn()
task.wait()
assert(complete == 0 and notify:CanPromptOptInAsync())
fails("currently in progress", avatar.PromptAllowInventoryReadAccess, avatar)

local t = game:GetService("TeleportService")
local returned = false
local first = task.spawn(function()
    t:PromptExperienceDetailsAsync(p, 0)
    returned = true
end)
assert(coroutine.status(first) == "suspended")
fails("already has prompt in progress", t.PromptExperienceDetailsAsync, t, p, 0)
fails("Unable to cast string to int64", t.PromptExperienceDetailsAsync, t, p, "bad")
task.wait()
assert(not returned and coroutine.status(first) == "suspended")
task.cancel(first)
assert(coroutine.status(first) == "dead")
fails("already has prompt in progress", t.PromptExperienceDetailsAsync, t, p, 1)
fails("server DataModel", game:GetService("StudioTestService").EndTest, game:GetService("StudioTestService"), "test")
print("QA", "desktop services ok")
