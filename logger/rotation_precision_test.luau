-- Studio references on both sides of the inverse cosine range reduction.
local linear=Enum.KeyInterpolationMode.Linear
local curve=Instance.new("RotationCurve")
local function matrix(cf)
    return string.format("%.10g %.10g %.10g %.10g %.10g %.10g %.10g %.10g %.10g",select(4,cf:GetComponents()))
end
local function compare(i,rotation,lerp)
    local a=CFrame.Angles(i/16,-i/32,.125)
    local b=CFrame.Angles(-i/64,.5,i/8)
    local alpha=(i%15+1)/16
    curve:InsertKey(RotationCurveKey.new(0,a,linear))
    curve:InsertKey(RotationCurveKey.new(1,b,linear))
    assert(matrix(curve:GetValueAtTime(alpha))==rotation,"RotationCurve "..i)
    assert(matrix(a:Lerp(b,alpha))==(lerp or rotation),"CFrame:Lerp "..i)
end
compare(57,
    "0.4836102724 -0.8656630516 0.1294166148 0.3817111254 0.3416403532 0.8588239551 -0.7876660824 -0.3659363389 0.4956539869")
compare(68,
    "-0.5014277697 -0.8017452955 -0.3252296448 0.6764631271 -0.5976506472 0.4303614497 -0.5394141078 -0.00421063602 0.842030108",
    "-0.5014282465 -0.8017455339 -0.325229764 0.6764632463 -0.597651124 0.4303615689 -0.539414227 -0.00421063602 0.8420300484")
compare(135,
    "-0.4654670954 0.1144334078 0.8776363134 0.6559933424 -0.6210651398 0.4288950562 0.5941492319 0.7753600478 0.2140177488")
compare(650,
    "0.6917772293 0.2674575448 -0.6707538962 -0.1270747036 -0.869294405 -0.4776815176 -0.7108419538 0.4156850576 -0.56737113")
compare(874,
    "-0.5821118355 -0.4764982462 -0.6588591933 0.685205698 -0.7237210274 -0.08198182285 -0.4377660453 -0.4991766214 0.7477858067")
compare(978,
    "0.3459516764 -0.4193598032 0.8393181562 -0.8274179697 0.2854132056 0.4836516976 -0.4423766136 -0.8617870212 -0.2482466698")
curve:Destroy()
