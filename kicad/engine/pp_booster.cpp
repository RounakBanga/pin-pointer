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

#include "pp_booster.h"
#include "pp_text.h"

#include <cmath>
#include <cstdlib>
#include <map>
#include <sstream>

namespace
{
std::vector<double> parseDoubles( const std::string& aList )
{
    std::vector<double> out;
    std::istringstream  ss( aList );
    std::string         tok;

    while( ss >> tok )
        out.push_back( std::strtod( tok.c_str(), nullptr ) );

    return out;
}

std::vector<int> parseInts( const std::string& aList )
{
    std::vector<int> out;
    std::istringstream ss( aList );
    std::string        tok;

    while( ss >> tok )
        out.push_back( std::atoi( tok.c_str() ) );

    return out;
}
} // namespace


std::optional<std::string> PP_BOOSTER::Parse( const std::string& aModelText )
{
    m_trees.clear();
    m_featureNames.clear();

    std::istringstream               in( aModelText );
    std::string                      line;
    std::map<std::string, std::string> block;
    bool                             inTree = false;

    auto flush = [&]()
    {
        if( !inTree )
            return;

        TREE t;
        int  leaves = block.count( "num_leaves" ) ? std::atoi( block["num_leaves"].c_str() ) : 1;

        t.splitFeature = parseInts( block["split_feature"] );
        t.threshold = parseDoubles( block["threshold"] );
        t.decisionType = parseInts( block["decision_type"] );
        t.leftChild = parseInts( block["left_child"] );
        t.rightChild = parseInts( block["right_child"] );
        t.leafValue = parseDoubles( block["leaf_value"] );

        if( t.leafValue.empty() || ( leaves > 1 && t.splitFeature.empty() ) )
            m_trees.clear(); // flagged below
        else
            m_trees.push_back( std::move( t ) );

        block.clear();
        inTree = false;
    };

    while( std::getline( in, line ) )
    {
        line = PP_TEXT::Strip( line );

        if( line.empty() )
            continue;

        if( line.rfind( "Tree=", 0 ) == 0 )
        {
            flush();
            inTree = true;
            continue;
        }

        if( line == "end of trees" )
        {
            flush();
            break;
        }

        size_t eq = line.find( '=' );

        if( eq == std::string::npos )
            continue;

        std::string key = line.substr( 0, eq );
        std::string val = line.substr( eq + 1 );

        if( inTree )
        {
            block[key] = val;
        }
        else if( key == "feature_names" )
        {
            std::istringstream ss( val );
            std::string        tok;

            while( ss >> tok )
                m_featureNames.push_back( tok );
        }
        else if( key == "objective" && val.find( "lambdarank" ) == std::string::npos
                 && val.find( "regression" ) == std::string::npos && val.find( "rank" ) == std::string::npos )
        {
            return "unsupported objective: " + val;
        }
    }

    flush();

    if( m_trees.empty() )
        return "model contains no trees";

    for( const TREE& t : m_trees )
    {
        for( int d : t.decisionType )
        {
            if( d & 1 )
                return "categorical splits are not supported";
        }
    }

    return std::nullopt;
}


double PP_BOOSTER::Predict( const std::vector<float>& aFeatures ) const
{
    double score = 0.0;

    for( const TREE& t : m_trees )
    {
        if( t.splitFeature.empty() )
        {
            score += t.leafValue[0];   // single-leaf tree
            continue;
        }

        int node = 0;

        while( node >= 0 )
        {
            size_t f = static_cast<size_t>( t.splitFeature[node] );
            double v = f < aFeatures.size() ? static_cast<double>( aFeatures[f] ) : 0.0;
            int    decision = t.decisionType[node];
            int    missingType = ( decision >> 2 ) & 3;   // 0 none, 1 zero, 2 nan
            bool   defaultLeft = ( decision & 2 ) != 0;

            if( std::isnan( v ) && missingType != 2 )
                v = 0.0;

            bool goLeft;

            if( ( missingType == 1 && std::fabs( v ) <= 1e-35 ) || ( missingType == 2 && std::isnan( v ) ) )
                goLeft = defaultLeft;
            else
                goLeft = v <= t.threshold[node];

            node = goLeft ? t.leftChild[node] : t.rightChild[node];
        }

        score += t.leafValue[static_cast<size_t>( ~node )];
    }

    return score;
}
