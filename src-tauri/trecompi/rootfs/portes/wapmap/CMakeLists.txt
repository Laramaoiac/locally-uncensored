# WapMap para Linux. FONTES = WapMap já com wapmap.patch; HGE, LUA e STB = pastas dos repositórios.
cmake_minimum_required(VERSION 3.16)
project(wapmap C CXX)
set(CMAKE_CXX_STANDARD 20)
if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()
find_package(Threads REQUIRED)
find_package(SDL2 REQUIRED)

file(STRINGS ${CMAKE_CURRENT_SOURCE_DIR}/fontes.txt LISTA)
list(TRANSFORM LISTA PREPEND ${FONTES}/)
file(GLOB PORTE ${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp)
set(AJUDA)
foreach(a hgecolor hgefont hgerect hgesprite hgestrings hgevector hgeanim hgeparticle hgepmanager)
  list(APPEND AJUDA ${HGE}/src/helpers/${a}.cpp)
endforeach()
file(GLOB LUAS ${LUA}/*.c)
list(FILTER LUAS EXCLUDE REGEX "/(lua|luac|onelua|ltests)\\.c$")
set(Z ${HGE}/src/zlib-1.2.5)
foreach(a adler32 compress crc32 deflate inffast inflate inftrees trees uncompr zutil)
  list(APPEND ZLIB ${Z}/${a}.c)
endforeach()

# O código do WapMap conta com a tolerância do MSVC: conversões soltas e char com sinal (no ARM não é o padrão).
set(CMAKE_C_FLAGS "${CMAKE_C_FLAGS} -w -fsigned-char")
set(CMAKE_CXX_FLAGS "${CMAKE_CXX_FLAGS} -w -fpermissive -fsigned-char -fno-strict-aliasing -fwrapv -U_FORTIFY_SOURCE")

# Os auxiliares da HGE usam min e max sem prefixo.
set_source_files_properties(${AJUDA} PROPERTIES COMPILE_OPTIONS "-include${CMAKE_CURRENT_SOURCE_DIR}/win/minmax.h")

add_executable(wapmap ${LISTA} ${PORTE} ${AJUDA} ${LUAS} ${ZLIB})
target_compile_definitions(wapmap PRIVATE NOMINMAX WAP_MAP WAP_TOOLS SI_CONVERT_GENERIC HAVE_UNISTD_H)
target_compile_options(wapmap PRIVATE $<$<COMPILE_LANGUAGE:CXX>:-include${CMAKE_CURRENT_SOURCE_DIR}/win/prefixo.h>)
target_include_directories(wapmap PRIVATE win ${FONTES}/incl ${FONTES}/shared ${FONTES} ${HGE}/include ${LUA} ${Z} ${STB} ${SDL2_INCLUDE_DIRS})
target_link_libraries(wapmap PRIVATE SDL2::SDL2 Threads::Threads ${CMAKE_DL_LIBS} m)
