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

#ifndef PP_ENGINE_H
#define PP_ENGINE_H

#include "pp_model.h"
#include "pp_types.h"

#include <unordered_map>
#include <vector>

/**
 * Stateless suggestion engine: a pure function of (model, query). Thread-safe for concurrent Suggest()
 * calls because it never mutates the model.
 */
class PP_ENGINE
{
public:
    explicit PP_ENGINE( const PP_MODEL& aModel ) : m_model( aModel ) {}

    /// Top-3 suggestions, omission flags and rule notes for one hovered anchor-chip pin.
    PP_RESULT Suggest( const PP_QUERY& aQuery ) const;

    /// Ranking rules applied after the re-ranker (port of rules/repeat.py): a net is pulled once, and parts the
    /// editor cannot place go last.
    static void Demote( std::vector<PP_CANDIDATE>& aCandidates, const PP_QUERY& aQuery );

    /// Stage 2 feature vector for one candidate, in the model's feature order.
    std::vector<float> BuildFeatureVector( const PP_CANDIDATE& aCandidate, const PP_QUERY& aQuery ) const;

    /// Suppress low-information labels and enforce role diversity (Stage 3 of the Python engine).
    std::vector<PP_CANDIDATE> FilterAndDiversify( const std::vector<PP_CANDIDATE>& aCandidates,
                                                  const std::vector<std::string>& aPinFunctions ) const;

private:
    typedef std::unordered_map<std::string, double> FEATURE_MAP;

    void queryFeatures( const PP_QUERY& aQuery, FEATURE_MAP& aFeatures ) const;
    void candidateFeatures( const PP_CANDIDATE& aCandidate, const PP_QUERY& aQuery, FEATURE_MAP& aFeatures ) const;
    std::vector<float> assembleVector( const FEATURE_MAP& aFeatures ) const;

    const PP_MODEL& m_model;
};

#endif // PP_ENGINE_H
