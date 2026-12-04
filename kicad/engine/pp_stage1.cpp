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

#include "pp_stage1.h"

#include <algorithm>

void PP_STAGE1::SetParams( int aShortlistSize, int aNMin, int aNAbstain )
{
    m_shortlistSize = aShortlistSize;
    m_nMin = aNMin;
    m_nAbstain = aNAbstain;
}


void PP_STAGE1::AddTable( int aLevel, const std::string& aKey, TABLE aTable )
{
    if( aLevel < 0 || aLevel > 3 )
        return;

    if( aLevel == 0 )
        m_chipPinOrder.push_back( aKey );

    m_tables[aLevel][aKey] = std::move( aTable );
}


const PP_STAGE1::TABLE* PP_STAGE1::FindTable( int aLevel, const std::string& aKey ) const
{
    if( aLevel < 0 || aLevel > 3 )
        return nullptr;

    auto it = m_tables[aLevel].find( aKey );
    return it == m_tables[aLevel].end() ? nullptr : &it->second;
}


std::vector<PP_CANDIDATE> PP_STAGE1::Predict( const std::string& aChipKey, const std::string& aChipFamily,
                                              const std::string& aPinKey,
                                              const std::vector<std::string>& aPinFunctions,
                                              const std::set<std::string>& aExclude ) const
{
    struct LEVEL
    {
        int         level;
        std::string name;
        const TABLE* table;
    };

    std::vector<LEVEL> levels;
    levels.push_back( { 0, "chip+pin", FindTable( 0, Key( aChipKey, aPinKey ) ) } );

    for( const std::string& func : aPinFunctions )
    {
        levels.push_back( { 1, "chip+func(" + func + ")", FindTable( 1, Key( aChipKey, func ) ) } );
        levels.push_back( { 2, "family+func(" + func + ")", FindTable( 2, Key( aChipFamily, func ) ) } );
        levels.push_back( { 3, "func(" + func + ")", FindTable( 3, func ) } );
    }

    // Insertion-ordered candidate map: a better (lower) level replaces the value but keeps the position.
    std::vector<PP_CANDIDATE>                 candidates;
    std::unordered_map<std::string, size_t>   index;

    for( const LEVEL& lv : levels )
    {
        if( !lv.table || lv.table->denom < m_nMin )
            continue;

        int denom = lv.table->denom;

        for( const LABEL_COUNT& lc : lv.table->counts )
        {
            if( aExclude.count( lc.label ) )
                continue;

            auto it = index.find( lc.label );

            if( it != index.end() && !( lv.level < candidates[it->second].backoffLevel ) )
                continue;

            PP_CANDIDATE c;
            c.label = lc.label;
            c.pSeen = denom > 0 ? static_cast<double>( lc.count ) / denom : 0.0;
            c.nSupport = lc.count;
            c.nDenominator = denom;
            c.backoffLevel = lv.level;
            c.backoffName = lv.name;

            if( it == index.end() )
            {
                index[lc.label] = candidates.size();
                candidates.push_back( std::move( c ) );
            }
            else
            {
                candidates[it->second] = std::move( c );
            }
        }
    }

    std::stable_sort( candidates.begin(), candidates.end(),
                      []( const PP_CANDIDATE& a, const PP_CANDIDATE& b )
                      {
                          if( a.pSeen != b.pSeen )
                              return a.pSeen > b.pSeen;

                          return a.nSupport > b.nSupport;
                      } );

    if( candidates.size() > static_cast<size_t>( m_shortlistSize ) )
        candidates.resize( m_shortlistSize );

    for( size_t i = 0; i < candidates.size(); ++i )
        candidates[i].rank = static_cast<int>( i ) + 1;

    bool allBelow = true;

    for( const PP_CANDIDATE& c : candidates )
        allBelow &= c.nSupport < m_nAbstain;

    if( candidates.empty() || allBelow )
        return {};

    return candidates;
}
