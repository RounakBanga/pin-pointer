/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * This program is free software: you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation, either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful, but
 * WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License along
 * with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#ifndef PP_TEXT_H
#define PP_TEXT_H

#include <string>
#include <string_view>
#include <vector>

/// Small ASCII-only text helpers; they mirror the Python reference implementation byte for byte.
namespace PP_TEXT
{
std::string Lower( std::string_view aStr );
std::string Upper( std::string_view aStr );
/// Upper-case UTF-8 text like Python's str.upper() for Latin, Greek and Cyrillic letters (other scripts unchanged).
std::string UpperUtf8( std::string_view aStr );
std::string Strip( std::string_view aStr );
bool        StartsWith( std::string_view aStr, std::string_view aPrefix );
bool        Contains( std::string_view aStr, std::string_view aNeedle );
std::string ReplaceAll( std::string aStr, std::string_view aFrom, std::string_view aTo );
std::vector<std::string> Split( std::string_view aStr, char aSep );
/// Whitespace-delimited tokens (Python str.split() with no argument).
std::vector<std::string> SplitWs( std::string_view aStr );
} // namespace PP_TEXT

#endif // PP_TEXT_H
