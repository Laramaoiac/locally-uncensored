-- Posto pela mesa do Trecompi: cada texto do jogo é trocado pela tradução na hora de desenhar. O código do jogo não muda.
-- As traduções estão em zz_traducao.txt: original, uma tabulação e o texto novo. Uma terceira coluna marca os que já mudaram no código.
local g, arquivos = love.graphics, love.filesystem
if not g then return end
local T, F, P, era, sem, alta, usa = {}, {}, {}, {}, {}, {}, ""
local OUTRAS = "[\194-\244][\128-\191]*"

for linha in arquivos.lines("zz_traducao.txt") do
  local a, b, no_codigo = linha:match("^([^\t]*)\t([^\t]*)\t?(.*)$")
  if a == "=sem" or a == "=alta" then
    for x, y in b:gmatch("(%S+)=(%S*)") do (a == "=sem" and sem or alta)[x] = y end
  elseif a == "=usa" then
    usa = b
  elseif a then
    local solta = {n = "\n", r = "\r", t = "\t"}
    a, b = a:gsub("\\(.)", solta):gsub("\\\\", "\\"), b:gsub("\\(.)", solta):gsub("\\\\", "\\")
    era[b] = a
    if no_codigo == "" then T[a] = b end
  end
end

local traduzir

-- "Fase %d" vira um molde: o que o jogo pôs no lugar do código entra na tradução.
local ESPACO = "%%%%[%-+ #%d%.%%]*([diufgxXsc])"
local function molde(a, b)
  local function preparar(t) return (t:gsub("%%%%", "\1"):gsub("%p", "%%%0")) end
  local p = "^" .. preparar(a):gsub(ESPACO, function(tipo) return tipo == "s" and "(.-)" or tipo == "c" and "(.)" or tipo:lower() == "x" and "(%x+)" or "([%-+%d.,]+)" end):gsub("\1", "%%%%") .. "$"
  b = b:gsub("%%%%", "\1")
  return function(s)
    local c, i = {s:match(p)}, 0
    if not c[1] then return end
    return (b:gsub("%%[%-+ #%d%.]*[diufgxXsc]", function() i = i + 1 return traduzir(c[i] or "") or c[i] end):gsub("\1", "%%"))
  end
end

for a, b in pairs(T) do
  if a:find("%%[%-+ #%d%.]*[diufgxXsc]") then P[#P + 1] = molde(a, b)
  elseif a:find("^[%s:,.(]") or a:find("[%s:(=/+-]$") then F[#F + 1] = a end
end
table.sort(F, function(x, y) return #x > #y end)

local function letras(s) return #(s:gsub("[%s%d%p]", "")) end
local function no_meio(s, i) return s:find("^[%a\128-\255][%a\128-\255]", i) ~= nil end

-- "Pontos: " .. n, juntado pelo jogo: troca os pedaços que conhece, se eles são a maior parte do texto.
local function pedacos(s)
  local r, p, novas = {}, 1, 0
  while p <= #s do
    local ini, qual
    for _, k in ipairs(F) do
      local i = s:find(k, p, true)
      if i and (not ini or i < ini) and not (i > 1 and no_meio(s, i - 1)) and not no_meio(s, i + #k - 1) then ini, qual = i, k end
    end
    local meio = s:sub(p, (ini or #s + 1) - 1)
    if meio ~= "" then
      local a, m, z = meio:match("^([%s%p%d]*)(.-)([%s%p%d]*)$")
      if T[m] then r[#r + 1], novas = a .. T[m] .. z, novas + letras(m) else r[#r + 1] = meio end
    end
    if not ini then break end
    r[#r + 1], novas, p = T[qual], novas + letras(qual), ini + #qual
  end
  if novas > 0 and novas * 2 >= letras(s) then return table.concat(r) end
end

-- Um texto que aparece letra por letra: mostra o mesmo tanto da tradução.
local feitos, quantos, comecos = {}, 0, nil
local function crescendo(s)
  if #s < 4 then return end
  local vinha
  for i = 1, 4 do vinha = vinha or feitos[s:sub(1, #s - i)] ~= nil and #s - i > 2 end
  if not vinha then return end
  if not comecos then
    comecos = {}
    for k in pairs(T) do
      local c = k:sub(1, 4)
      comecos[c] = comecos[c] or {}
      table.insert(comecos[c], k)
    end
  end
  for _, k in ipairs(comecos[s:sub(1, 4)] or {}) do
    if #k > #s and k:sub(1, #s) == s then
      local t = T[k]
      local n = math.ceil(#t * #s / #k)
      while (t:byte(n + 1) or 0) > 127 and t:byte(n + 1) < 192 do n = n + 1 end
      return t:sub(1, n)
    end
  end
end

local maiusculas, juntos
local function achar(s)
  if T[s] then return T[s] end
  local a, m, z = s:match("^(%s*)(.-)(%s*)$")
  if m == "" then return end
  if T[m] then return a .. T[m] .. z end
  if not maiusculas then
    maiusculas, juntos = {}, {}
    for k in pairs(T) do maiusculas[k:upper()], juntos[k:gsub("%s+", " ")] = k, k end
  end
  if m == m:upper() and maiusculas[m] then return a .. T[maiusculas[m]]:upper():gsub(OUTRAS, alta) .. z end
  if m:find("\n", 1, true) then
    local k, larga, mudou = juntos[(m:gsub("%s+", " "))], 0, false
    if k then -- o jogo quebrou as linhas dele: quebra a tradução na mesma largura
      for l in m:gmatch("[^\n]+") do larga = math.max(larga, #l) end
      local r, n = {}, 0
      for p in T[k]:gmatch("%S+") do
        n = n + #p + 1
        r[#r + 1] = (#r == 0 and "" or n > larga + 1 and "\n" or " ") .. p
        if n > larga + 1 then n = #p + 1 end
      end
      return a .. table.concat(r) .. z
    end
    local r = m:gsub("[^\n]+", function(l) local t = achar(l) mudou = mudou or t return t end)
    if mudou then return a .. r .. z end
  end
  for i = 1, #P do
    local r = P[i](m)
    if r then return a .. r .. z end
  end
  return pedacos(s) or crescendo(s)
end

function traduzir(s)
  local r = feitos[s]
  if r == nil then
    if quantos > 5000 then feitos, quantos = {}, 0 end
    r = not era[s] and achar(s) or false
    feitos[s], quantos = r, quantos + 1
  end
  return r
end

-- A letra do jogo pode não ter os acentos: aí vai sem eles, e se nem assim der, fica o original.
local cabem = setmetatable({}, {__mode = "k"})
local function tem(fonte, t)
  t = t:gsub("[%c ]", "")
  return t == "" or fonte:hasGlyphs(t)
end

local function na_letra(t, s, fonte)
  fonte = fonte or g.getFont()
  if not fonte or not fonte.hasGlyphs then return t end
  local c = cabem[fonte] or {}
  cabem[fonte] = c
  if c[t] == nil then
    local r = t
    if not tem(fonte, r) then r = t:gsub(OUTRAS, sem) end
    c[t] = tem(fonte, r) and r or not tem(fonte, s) and t or s
  end
  return c[t]
end

local function texto(t, fonte)
  if type(t) == "string" then
    local r = traduzir(t)
    if not r and not t:find("[\128-\255]") then return t end
    return na_letra(r or t, t, fonte)
  elseif type(t) == "table" then -- {cor, texto, cor, texto...}
    local r = {}
    for k, x in pairs(t) do r[k] = type(x) == "string" and texto(x, fonte) or x end
    return r
  end
  return t
end

local function fonte_de(x) return type(x) == "userdata" and x.typeOf and x:typeOf("Font") and x or nil end

local classes = debug and debug.getregistry and debug.getregistry() or {}
local largura = classes.Font and classes.Font.getWidth

-- A tradução é mais comprida que o original e passa da borda, onde ele cabia: vai mais estreita.
local function caber(t, novo, fonte, x, y, r, sx, sy, ...)
  local velho = type(t) == "string" and (era[t] or novo ~= t and t)
  if velho and largura and g.transformPoint and type(x) == "number" and type(y) == "number" and (r or 0) == 0 then
    fonte = fonte or g.getFont()
    local tela, antes, agora, s = g.getCanvas(), largura(fonte, velho), largura(fonte, novo), sx or 1
    tela = type(tela) == "userdata" and tela:getWidth() or g.getWidth()
    local ini, fim = g.transformPoint(x, y), g.transformPoint(x + agora * s, y)
    if agora > antes and ini < tela and fim > tela and g.transformPoint(x + antes * s, y) <= tela then
      sx, sy = s * math.max(0.5, (tela - ini) / (fim - ini)), sy or s
    end
  end
  return x, y, r, sx, sy, ...
end

local desenhar, desenhar_em = g.print, g.printf
g.print = function(t, a, ...)
  local f = fonte_de(a)
  local novo = texto(t, f)
  if f then return desenhar(novo, f, caber(t, novo, f, ...)) end
  return desenhar(novo, caber(t, novo, nil, a, ...))
end
g.printf = function(t, a, ...) return desenhar_em(texto(t, fonte_de(a)), a, ...) end
for _, nome in ipairs({"newText", "newTextBatch"}) do
  local original = g[nome]
  if original then g[nome] = function(f, t, ...) return original(f, texto(t, f), ...) end end
end
for _, classe in ipairs({"Text", "TextBatch"}) do
  for _, nome in ipairs({"set", "setf", "add", "addf"}) do
    local m = classes[classe]
    local original = m and m[nome]
    if original then m[nome] = function(eu, t, ...) return original(eu, texto(t, eu:getFont()), ...) end end
  end
end
for _, nome in ipairs({"getWidth", "getWrap"}) do
  local original = classes.Font and classes.Font[nome]
  if original then classes.Font[nome] = function(eu, t, ...) return original(eu, texto(t, eu), ...) end end
end
if love.window and love.window.showMessageBox then
  local original = love.window.showMessageBox
  love.window.showMessageBox = function(titulo, t, ...)
    local r = {...}
    if type(r[1]) == "table" then r[1] = texto(r[1]) end
    return original(traduzir(titulo) or titulo, traduzir(t) or t, unpack(r))
  end
end

-- A letra que vem com o LÖVE só escreve com o alfabeto latino.
local letra = "zz_letra.ttf"
if (arquivos.getInfo or arquivos.exists)(letra) and not tem(g.newFont(12), usa) then
  local original = g.newFont
  g.newFont = function(a, ...)
    if a == nil or type(a) == "number" then return original(letra, a or 12, ...) end
    return original(a, ...)
  end
  g.setNewFont = function(...)
    local f = g.newFont(...)
    g.setFont(f)
    return f
  end
  g.setFont(g.newFont(12))
end
