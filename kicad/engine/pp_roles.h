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

#ifndef PP_ROLES_H
#define PP_ROLES_H

#include <string>
#include <string_view>
#include <vector>

/// What the *other* pins of a component touch; input to role inference.
struct PP_OTHER_NET
{
    std::string name;
    bool        isPowerRail = false;
    bool        nameIsAuto = false;
};

/// Role inference (port of features/roles.py): how is a component used on a pin's net?
namespace PP_ROLES
{
bool IsPositiveRail( std::string_view aNetName );
bool IsGround( std::string_view aNetName );

std::string InferRole( std::string_view aFamily, std::string_view aRef, std::string_view aValue,
                       const std::vector<PP_OTHER_NET>& aOtherNets, int aTargetNetMembers );

/// Level-2 label: family:role[:value_bucket]; level-3 for ICs: part_key:role.
std::string LabelFull( std::string_view aFamily, std::string_view aPartKey, std::string_view aRole,
                       std::string_view aValueBucket );
} // namespace PP_ROLES

#endif // PP_ROLES_H
