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

#ifndef PP_NORMALIZE_H
#define PP_NORMALIZE_H

#include <optional>
#include <string>
#include <string_view>

/**
 * Component value / family / part-key normalisation.
 *
 * This is a faithful port of src/pinpointer/normalize/values.py. The model was trained on the labels this
 * code produces, so behaviour (including quirks) must not drift; parity is tested against the Python code.
 */
namespace PP_NORMALIZE
{
std::optional<double> ParseResistorValue( std::string_view aValue );
std::optional<double> ParseCapacitorValue( std::string_view aValue );

/// Bucket string such as "4.7k-10k" or "100nF-1uF"; "unknown" when the value is not parseable.
std::string GetValueBucket( std::string_view aValue, std::string_view aFamily );

/// Family from reference prefix, then lib_id prefix, then keywords; "other" when nothing matches.
std::string DetectFamily( std::string_view aRef, std::string_view aLibId, std::string_view aValue = {},
                          std::string_view aKeywords = {} );

/// True for test points, mounting holes, fiducials, net-ties, power flags, ...
bool IsStoplist( std::string_view aRef, std::string_view aFamily, std::string_view aValue = {},
                 std::string_view aKeywords = {} );

/// Canonical part key for ICs and modules (packaging codes stripped, upper case, '-' separated).
std::string NormalizePartKey( std::string_view aLibId, std::string_view aValue );

/// Python float() semantics for the strings that survive value cleaning.
std::optional<double> ParseFloat( const std::string& aStr );
} // namespace PP_NORMALIZE

#endif // PP_NORMALIZE_H
