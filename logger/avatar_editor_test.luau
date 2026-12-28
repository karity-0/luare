local service = game:GetService("AvatarEditorService")
local rules = service:GetAvatarRulesAsync()
assert(rules.Scales.Height.Min == .9 and rules.Scales.Width.Max == 1)
assert(#rules.WearableAssetTypes > 30 and rules.WearableAssetTypes[1].Id ~= nil)
local expected = rules.BodyColorsPalette[1].HexColor
rules.BodyColorsPalette[1].HexColor = ""
assert(service:GetAvatarRules().BodyColorsPalette[1].HexColor == expected)
local heads = service:GetHeadShapesAsync()
assert(type(heads[1]) == "string" and #heads > 1)
heads[1] = "changed"
assert(service:GetHeadShapesAsync()[1] ~= "changed")
local d = Instance.new("HumanoidDescription")
d.Name = "avatar"
d.HeightScale = .1
d.WidthScale = .835
d.DepthScale = .4
local adjusted = service:ConformToAvatarRulesAsync(d)
assert(adjusted.Name == d.Name and adjusted ~= d and not adjusted.Parent)
assert(math.abs(adjusted.WidthScale - .84) < 1e-6 and math.abs(adjusted.HeightScale - .9) < 1e-6)
assert(adjusted.DepthScale == 1 and d.Pants == 0 and d.HeightScale < .2)
assert(table.find(rules.DefaultClothingAssetLists.DefaultPantAssetIds, adjusted.Pants))
assert(table.find(rules.DefaultClothingAssetLists.DefaultShirtAssetIds, adjusted.Shirt))
d.Shirt = 234
local dressed = service:CheckApplyDefaultClothing(d)
assert(dressed.Shirt == d.Shirt and dressed.Pants > 0 and dressed.HeightScale == d.HeightScale)
d.TorsoColor = Color3.fromRGB(44,44,44)
assert(service:CheckApplyDefaultClothingAsync(d) ~= nil)
d.TorsoColor = Color3.fromRGB(45,45,45)
assert(select("#",service:CheckApplyDefaultClothingAsync(d)) == 1 and service:CheckApplyDefaultClothingAsync(d) == nil)
d.LeftLegColor = d.TorsoColor
local clone = service:ConformToAvatarRules(d)
assert(clone.Pants > 0 and clone.LeftLegColor == d.LeftLegColor)
clone.LeftLegColor = Color3.new(1,1,1)
assert(clone.LeftLegColor ~= d.LeftLegColor)
d.Pants = 15
assert(service:CheckApplyDefaultClothingAsync(d) == nil)
assert(not pcall(service.GetInventoryAsync,service,{}))
local item = Enum.AvatarItemType.Asset
assert(#service:GetBatchItemDetailsAsync({},item) == 0)
assert(not pcall(service.GetBatchItemDetails,service,table.create(101,0),item))
assert(not pcall(service.GetBatchItemDetailsAsync,service,{"x"},item))
print("QA", "avatar editor ok")
